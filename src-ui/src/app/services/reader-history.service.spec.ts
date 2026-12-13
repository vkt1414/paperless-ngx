import { ReaderHistoryService } from './reader-history.service'

describe('ReaderHistoryService', () => {
  const messages = [{ role: 'user' as const, content: 'Question' }]
  let history: ReaderHistoryService

  beforeEach(() => {
    jest.useFakeTimers()
    history = new ReaderHistoryService()
    history.open(1, 42)
    history.save(42, messages)
  })

  afterEach(() => {
    history.clearAll()
    history.ngOnDestroy()
    jest.useRealTimers()
  })

  it('isolates users and documents and clears on logout', () => {
    expect(history.open(1, 43)).toEqual([])
    expect(history.open(1, 42)).toEqual(messages)
    expect(history.open(2, 42)).toEqual([])
    history.save(42, messages)
    history.clearAll()
    expect(history.open(2, 42)).toEqual([])
  })

  it('expires each chat independently without extending retention on read', () => {
    const expired = jest.fn()
    history.expired.subscribe(expired)
    jest.advanceTimersByTime(3600000)
    history.save(43, messages)
    history.open(1, 42)
    jest.advanceTimersByTime(23 * 3600000)
    expect(expired).toHaveBeenCalledWith(42)
    expect(history.open(1, 42)).toEqual([])
    expect(history.open(1, 43)).toEqual(messages)
  })

  it('caps messages and evicts the oldest document', () => {
    history.save(42, Array(70).fill(messages[0]))
    expect(history.open(1, 42)).toHaveLength(60)
    for (let id = 1; id <= 20; id++) history.save(id, messages)
    expect(history.open(1, 42)).toEqual([])
  })
})
