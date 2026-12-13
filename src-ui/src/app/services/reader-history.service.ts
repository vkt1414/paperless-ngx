import { Injectable, OnDestroy, signal } from '@angular/core'
import { Subject } from 'rxjs'
import { environment } from 'src/environments/environment'
import type { ChatMessage } from './chat.service'

interface Conversation {
  documentId: number
  expires: number
  messages: ChatMessage[]
}

const DAY = 24 * 60 * 60 * 1000
const KEY = 'pngx.readerHistory.v1:' + environment.apiBaseUrl

@Injectable({ providedIn: 'root' })
export class ReaderHistoryService implements OnDestroy {
  private userId?: number
  private entries: Conversation[] = []
  private timer?: ReturnType<typeof setTimeout>
  readonly expired = new Subject<number>()
  readonly memoryOnly = signal(false)

  open(userId: number, documentId: number): ChatMessage[] {
    if (!userId) return []
    this.initialize(userId)
    return this.entries.find((e) => e.documentId === documentId)?.messages ?? []
  }

  initialize(userId: number): void {
    if (!userId) return
    if (this.userId !== userId) {
      this.userId = userId
      this.entries = []
      try {
        const saved = JSON.parse(sessionStorage.getItem(KEY) ?? 'null')
        if (saved?.userId === userId && Array.isArray(saved.entries)) {
          this.entries = saved.entries
            .filter(
              (entry: Conversation) =>
                Number.isFinite(entry?.expires) &&
                Array.isArray(entry.messages) &&
                entry.messages.every(
                  (m) =>
                    typeof m?.content === 'string' &&
                    (m.role === 'user' || m.role === 'assistant')
                )
            )
            .slice(-20)
        }
      } catch {
        // Ignore unreadable data. Persist checks whether storage is writable.
      }
    }
    this.prune()
  }

  save(documentId: number, messages: ChatMessage[]): void {
    if (!this.userId) return
    this.entries = this.entries.filter((e) => e.documentId !== documentId)
    if (messages.length) {
      this.entries.push({
        documentId,
        expires: Date.now() + DAY,
        messages: messages.slice(-60),
      })
    }
    this.entries = this.entries.slice(-20)
    this.prune()
  }

  clearAll(): void {
    this.userId = undefined
    this.entries = []
    this.prune()
  }

  private prune(): void {
    clearTimeout(this.timer)
    const now = Date.now()
    const stale = this.entries.filter((e) => e.expires <= now)
    this.entries = this.entries.filter((e) => e.expires > now)
    try {
      if (this.entries.length) {
        sessionStorage.setItem(
          KEY,
          JSON.stringify({
            userId: this.userId,
            entries: this.entries,
          })
        )
      } else {
        sessionStorage.removeItem(KEY)
      }
      this.memoryOnly.set(false)
    } catch {
      this.memoryOnly.set(true)
      // A previous snapshot must not resurrect cleared messages after a quota error.
      try {
        sessionStorage.removeItem(KEY)
      } catch {
        /* Storage disabled. */
      }
    }
    if (this.entries.length) {
      const next = Math.min(...this.entries.map((e) => e.expires))
      this.timer = setTimeout(() => this.prune(), next - now)
    }
    for (const entry of stale) this.expired.next(entry.documentId)
  }

  ngOnDestroy(): void {
    clearTimeout(this.timer)
    this.expired.complete()
  }
}
