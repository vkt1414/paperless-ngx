import { provideHttpClient } from '@angular/common/http'
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing'
import { TestBed } from '@angular/core/testing'
import { IndexStatusComponent } from './index-status.component'

describe('IndexStatusComponent', () => {
  it('gates chat until indexing completes and checks again after a document update', () => {
    jest.useFakeTimers()
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    })
    const fixture = TestBed.createComponent(IndexStatusComponent)
    const http = TestBed.inject(HttpTestingController)
    const ready = jest.fn()
    fixture.componentInstance.readiness.subscribe(ready)
    fixture.componentRef.setInput('documentId', 42)
    fixture.detectChanges()
    function flush(state: string, delay: number) {
      jest.advanceTimersByTime(delay)
      http
        .expectOne((r) => r.params.get('document_id') === '42')
        .flush({ state, pages: 93, elapsed: 75 })
      fixture.detectChanges()
    }
    flush('queued', 0)
    flush('indexing', 10000)
    expect(fixture.nativeElement.textContent).toContain('93 pages')
    expect(fixture.nativeElement.textContent).toContain('1:15')
    expect(ready).toHaveBeenLastCalledWith(false)
    flush('ready', 10000)
    expect(ready).toHaveBeenLastCalledWith(true)
    expect(fixture.nativeElement.textContent).toContain('Ready to chat')
    jest.advanceTimersByTime(20000)
    http.verify()
    fixture.componentRef.setInput('modified', 'changed')
    fixture.detectChanges()
    expect(ready).toHaveBeenLastCalledWith(false)
    flush('failed', 0)
    expect(ready).toHaveBeenLastCalledWith(false)
    fixture.destroy()
    jest.useRealTimers()
  })
})
