import {
  HttpClient,
  HttpDownloadProgressEvent,
  HttpEventType,
} from '@angular/common/http'
import { inject, Injectable, signal } from '@angular/core'
import { filter, map, Observable } from 'rxjs'
import { environment } from 'src/environments/environment'

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  isStreaming?: boolean
  references?: ChatReference[]
  badges?: CitationBadge[]
}

export interface CitationBadge {
  offset: number
  reference?: ChatReference
  page?: number
}

interface InlineMarker {
  offset: number
  id?: number
  page?: number
  indices?: number[]
}

export interface ChatHighlight {
  match?: 'exact' | 'phrase'
  page: number
  text?: string
  box: [number, number, number, number]
}

export interface ChatReference {
  id: number
  title: string
  pages?: number[]
  highlights?: ChatHighlight[]
}

@Injectable({ providedIn: 'root' })
export class CitationNavigation {
  readonly pending = signal<{ reference: ChatReference; page?: number } | null>(null)
}

export interface ParsedChatResponse {
  content: string
  references?: ChatReference[]
  badges?: CitationBadge[]
}

export const CHAT_METADATA_DELIMITER = '\n\n__PAPERLESS_CHAT_METADATA__'


export const CHAT_STATUS_PREFIX = '__PAPERLESS_CHAT_STATUS__'

// Collapse consecutive status lines (working indicator + timer) into the
// latest one only, so the timer overwrites itself like modern chat tools.
export function collapseChatStatus(content: string): string {
  const lines = content.split('\n')
  const out: string[] = []
  for (const line of lines) {
    if (line.startsWith(CHAT_STATUS_PREFIX)) {
      const text = line.slice(CHAT_STATUS_PREFIX.length)
      if (out.length && out[out.length - 1].startsWith('_') &&
          out[out.length - 1].endsWith('_')) {
        out[out.length - 1] = `_${text}_`
      } else {
        out.push(`_${text}_`)
      }
    } else {
      out.push(line)
    }
  }
  return out.join('\n')
}

export function parseChatResponse(response: string): ParsedChatResponse {
  const delimiterIndex = response.indexOf(CHAT_METADATA_DELIMITER)

  if (delimiterIndex === -1) {
    return { content: collapseChatStatus(response) }
  }

  const metadataString = response.slice(
    delimiterIndex + CHAT_METADATA_DELIMITER.length
  )

  try {
    const metadata = JSON.parse(metadataString) as {
      references?: ChatReference[]
      inline?: InlineMarker[]
    }

    const content = collapseChatStatus(response.slice(0, delimiterIndex))
    // Status lines precede the answer and collapse into a single timer.
    const start = response.startsWith(CHAT_STATUS_PREFIX) ? content.indexOf('\n') + 1 : 0
    const badges = metadata.inline?.map(({ offset, id, page, indices }) => {
      const ref = metadata.references?.find(r => r.id === id && r.pages?.includes(page))
      const highlights = ref?.highlights?.filter(h => h.page === page)
        .filter((_, i) => indices?.includes(i)) ?? []
      return {
        offset: start + offset, page,
        reference: ref ? { ...ref, highlights } : undefined,
      }
    })
    return {
      content, badges,
      references: metadata.references ?? [],
    }
  } catch {
    return {
      content: collapseChatStatus(response.slice(0, delimiterIndex)),
    }
  }
}

@Injectable({
  providedIn: 'root',
})
export class ChatService {
  // Bounded to this app session. Never persist document excerpts in web storage.
  readonly readerHistory = new Map<number, ChatMessage[]>()
  private http: HttpClient = inject(HttpClient)

  streamChat(documentId: number, prompt: string): Observable<string> {
    return this.http
      .post(
        `${environment.apiBaseUrl}documents/chat/`,
        {
          document_id: documentId,
          q: prompt,
        },
        {
          observe: 'events',
          reportProgress: true,
          responseType: 'text',
          withCredentials: true,
        }
      )
      .pipe(
        map((event) => {
          if (event.type === HttpEventType.DownloadProgress) {
            return (event as HttpDownloadProgressEvent).partialText!
          }
        }),
        filter((chunk) => !!chunk)
      )
  }
}
