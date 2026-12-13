import { HttpClient } from '@angular/common/http'
import {
  Component,
  EventEmitter,
  inject,
  Input,
  OnChanges,
  OnDestroy,
  Output,
  signal,
} from '@angular/core'
import {
  catchError,
  exhaustMap,
  of,
  Subscription,
  takeWhile,
  timer,
} from 'rxjs'
import { environment } from 'src/environments/environment'

interface IndexStatus {
  state: 'queued' | 'indexing' | 'ready' | 'failed' | 'unavailable' | 'disabled'
  pages?: number
  elapsed?: number
}

@Component({
  selector: 'pngx-index-status',
  template: `
    @if (status().state !== 'disabled') {
      <div
        role="status"
        class="small py-1"
        [class.text-success]="status().state === 'ready'"
      >
        @switch (status().state) {
          @case ('queued') {
            <span i18n>Waiting for indexing</span>
          }
          @case ('indexing') {
            <span i18n>Indexing for chat</span>
            @if (status().pages) {
              <span i18n> · {{ status().pages }} pages</span>
            }
            @if (status().elapsed) {
              <span> · {{ elapsed() }}</span>
            }
          }
          @case ('ready') {
            <span i18n>Ready to chat</span>
          }
          @case ('failed') {
            <span class="text-warning" i18n
              >Indexing failed · Checking again</span
            >
          }
          @default {
            <span i18n>Checking chat availability…</span>
          }
        }
      </div>
    }
  `,
})
export class IndexStatusComponent implements OnChanges, OnDestroy {
  @Input({ required: true }) documentId: number
  @Input() modified?: string
  @Output() readiness = new EventEmitter<boolean>()
  readonly status = signal<IndexStatus>({ state: 'unavailable' })
  private http = inject(HttpClient)
  private poll?: Subscription

  elapsed(): string {
    const seconds = Math.floor(this.status().elapsed ?? 0)
    return (
      Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0')
    )
  }

  ngOnChanges(): void {
    this.poll?.unsubscribe()
    this.status.set({ state: 'unavailable' })
    this.readiness.emit(false)
    this.poll = timer(0, 10000)
      .pipe(
        exhaustMap(() =>
          this.http
            .get<IndexStatus>(environment.apiBaseUrl + 'documents/chat/', {
              params: { document_id: this.documentId },
              withCredentials: true,
            })
            .pipe(catchError(() => of<IndexStatus>({ state: 'unavailable' })))
        ),
        takeWhile((s) => s.state !== 'ready' && s.state !== 'disabled', true)
      )
      .subscribe((s) => {
        this.status.set(s)
        this.readiness.emit(s.state === 'ready' || s.state === 'disabled')
      })
  }

  ngOnDestroy(): void {
    this.poll?.unsubscribe()
  }
}
