import { Pipe, PipeTransform } from '@angular/core'
import type { CitationBadge } from 'src/app/services/chat.service'
import { Marked, Renderer, Tokens } from 'marked'

const ALLOWED_LINK_PROTOCOLS = new Set(['http:', 'https:', 'mailto:'])

function allowedUrl(href: string): URL | null {
  try {
    const url = new URL(href)
    return ALLOWED_LINK_PROTOCOLS.has(url.protocol) ? url : null
  } catch {
    return null
  }
}

// Treat chat content as untrusted: no raw HTML, no images, and only
// absolute links. All escaping is done by marked's default renderer, and
// Angular's sanitizer runs on top of this as well.
const renderer: Partial<Renderer> = {
  html(this: Renderer, { raw, text }: Tokens.HTML | Tokens.Tag): string {
    return this.text({ type: 'text', raw, text })
  },
  image(this: Renderer, { raw, text }: Tokens.Image): string {
    return this.text({ type: 'text', raw, text })
  },
  link(this: Renderer, token: Tokens.Link): string {
    const url = allowedUrl(token.href)
    if (!url) return this.parser.parseInline(token.tokens)
    const anchor = Renderer.prototype.link
      .call(this, token)
      .replace('<a ', '<a target="_blank" rel="noopener noreferrer nofollow" ')
    if (!url.hostname) return anchor
    const hostname = this.text({ type: 'text', raw: '', text: url.hostname })
    return `${anchor} <span class="text-muted small">(${hostname})</span>`
  },
}

const markdown = new Marked({
  async: false,
  gfm: true,
  breaks: true,
  renderer,
})

function citationHtml(badge: CitationBadge, index: number): string {
  const { reference, page } = badge
  if (!reference || !Number.isSafeInteger(page)) {
    return '<span class="inline-citation unresolved" title="No verified page reference">? Unverified</span>'
  }
  const boxes = reference.highlights ?? []
  const [kind, symbol, label] = boxes.some((box) => box.match === 'exact')
    ? ['exact', '✓', 'Exact quote or value']
    : boxes.length
      ? ['phrase', '≈', 'Matching phrase']
      : ['page', '→', 'Page only']
  const excerpt = [...new Set(boxes.map((box) => box.text))].join(' … ')
  const title = [label, reference.title, excerpt]
    .filter(Boolean)
    .join(' · ')
    .replaceAll('&', '&amp;')
    .replaceAll('"', '&quot;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
  return `<a href="#cite-${index}" class="inline-citation ${kind}" title="${title}" aria-label="Page ${page}, ${title}">${symbol} p. ${page}</a>`
}

// Insert tokens before parsing so lists, emphasis and tables stay intact.
// Only generated markers may become links. Angular still sanitizes the result.
function withCitations(value: string, badges: CitationBadge[]): string {
  let prefix = '\uE000'
  while (value.includes(prefix)) prefix += '\uE000'
  const pattern = new RegExp('^' + prefix + '(\\d+)\uE001')
  let source = value
  for (let i = badges.length - 1; i >= 0; i--) {
    const { offset } = badges[i]
    if (!Number.isInteger(offset) || offset < 0 || offset > value.length)
      continue
    source =
      source.slice(0, offset) + prefix + i + '\uE001' + source.slice(offset)
  }
  const parser = new Marked({
    async: false,
    gfm: true,
    breaks: true,
    renderer,
    extensions: [
      {
        name: 'citation',
        level: 'inline',
        start: (src) => src.indexOf(prefix),
        tokenizer(src) {
          const match = pattern.exec(src)
          if (match)
            return { type: 'citation', raw: match[0], index: Number(match[1]) }
        },
        renderer(token) {
          return citationHtml(badges[token.index], token.index)
        },
      },
    ],
  })
  return (parser.parse(source) as string).replace(
    new RegExp(pattern.source.slice(1), 'g'),
    ''
  )
}

@Pipe({
  name: 'markdown',
})
export class MarkdownPipe implements PipeTransform {
  transform(
    value: string | null | undefined,
    badges?: CitationBadge[]
  ): string {
    if (!value) return ''
    if (badges?.length) return withCitations(value, badges)
    return markdown.parse(value) as string
  }
}
