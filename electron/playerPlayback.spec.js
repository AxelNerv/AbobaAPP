import { createRequire } from 'node:module'
import { describe, expect, it, vi } from 'vitest'
const { readPlayback } = createRequire(import.meta.url)('./playerPlayback.cjs')

describe('чтение состояния видео в плеере', () => {
  it('помнит короткий старт между опросами только для того же видео до загрузки', async () => {
    const doc = document.implementation.createHTMLDocument()
    const main = {}
    const frame = {
      parent: main, url: 'https://x.obrut.show/film', framesInSubtree: [],
      executeJavaScript: script => Function('document', 'return ' + script)(doc)
    }
    main.framesInSubtree = [frame]
    const read = () => readPlayback({ mainFrame: main }, frame.url)
    expect(await read()).toBeNull()
    const video = doc.body.appendChild(doc.createElement('video'))
    expect((await read()).pendingPlay).toBe(false)
    video.dispatchEvent(new window.Event('play'))
    video.dispatchEvent(new window.Event('pause'))
    expect(await read()).toMatchObject({ paused: true, pendingPlay: true })
    video.dispatchEvent(new window.Event('playing'))
    expect((await read()).pendingPlay).toBe(false)
    video.dispatchEvent(new window.Event('play'))
    video.replaceWith(doc.createElement('video'))
    expect((await read()).pendingPlay).toBe(false)
  })
  it('читает только запрошенный плеер, включая вложенное видео', async () => {
    const video = { executeJavaScript: vi.fn().mockResolvedValue({ time: 50, paused: false }) }
    const main = {}
    const top = { url: 'https://abc.obrut.show/embed/serial', parent: main,
      executeJavaScript: vi.fn().mockResolvedValue(null), framesInSubtree: [video] }
    const other = { url: 'https://ads.example.org/', parent: main, executeJavaScript: vi.fn() }
    main.framesInSubtree = [main, other, top]
    expect(await readPlayback({ mainFrame: main }, top.url)).toEqual({ time: 50, paused: false })
    expect(other.executeJavaScript).not.toHaveBeenCalled()
  })
  it('не подставляет чужое окно при исчезновении Turbo', async () => {
    const main = {}
    const other = { parent: main, url: 'https://other.obrut.show/', executeJavaScript: vi.fn() }
    main.framesInSubtree = [other]
    for (const src of ['https://missing.obrut.show/', 'https://obrut.show.evil.org/', 'file:///C:/test']) {
      expect(await readPlayback({ mainFrame: main }, src)).toBeNull()
    }
    expect(other.executeJavaScript).not.toHaveBeenCalled()
  })

  it('проверяет запуск прямого Collaps только на точном доверенном адресе', async () => {
    const main = {}
    const state = { time: 0, paused: true, readyState: 0 }
    const frame = {
      parent: main,
      url: 'https://api.ortified.ws/embed/kp/10453010',
      executeJavaScript: vi.fn().mockResolvedValue(state),
      framesInSubtree: []
    }
    main.framesInSubtree = [frame]
    expect(await readPlayback({ mainFrame: main }, frame.url)).toEqual(state)
    for (const url of ['https://other.ortified.ws/embed/kp/1', 'https://api.ortified.ws:8000/x',
      'https://name@api.ortified.ws/embed/kp/1']) {
      expect(await readPlayback({ mainFrame: main }, url)).toBeNull()
    }
    expect(frame.executeJavaScript).toHaveBeenCalledTimes(1)
  })
})
