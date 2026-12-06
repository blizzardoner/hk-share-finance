import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import test from 'node:test'

function loadServiceWorker(fetchImpl) {
  const listeners = new Map()
  const store = new Map()
  const cacheApi = {
    async open() {
      return {
        async addAll(urls) {
          for (const u of urls) store.set(u, { ok: true, url: u })
        },
        async put(req, res) {
          store.set(typeof req === 'string' ? req : req.url, res)
        },
        async match(req) {
          return store.get(typeof req === 'string' ? req : req.url)
        },
      }
    },
    async keys() { return [] },
    async delete() { return true },
    async match(req) {
      return store.get(typeof req === 'string' ? req : req.url)
    },
  }
  const context = vm.createContext({
    URL,
    caches: cacheApi,
    fetch: fetchImpl,
    self: {
      location: { origin: 'https://blizzardoner.github.io' },
      addEventListener(type, fn) { listeners.set(type, fn) },
      skipWaiting() { return Promise.resolve() },
      clients: { claim() { return Promise.resolve() } },
    },
  })
  const source = readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8')
  vm.runInContext(source, context)
  return { listeners, store }
}

test('service worker uses network-first with cache fallback for same-origin /data/', async () => {
  let online = true
  const { listeners } = loadServiceWorker(async () => {
    if (!online) throw new Error('offline')
    return { ok: true, body: 'fresh-hk-data', clone() { return { ok: true, body: 'fresh-hk-data' } } }
  })
  const fetchHandler = listeners.get('fetch')
  assert.equal(typeof fetchHandler, 'function')

  let responded
  fetchHandler({
    request: { method: 'GET', url: 'https://blizzardoner.github.io/hk-share-finance/data/stocks.json' },
    respondWith(promise) { responded = promise },
  })
  const first = await responded
  assert.equal(first.body, 'fresh-hk-data')

  online = false
  fetchHandler({
    request: { method: 'GET', url: 'https://blizzardoner.github.io/hk-share-finance/data/stocks.json' },
    respondWith(promise) { responded = promise },
  })
  const cached = await responded
  assert.equal(cached.body, 'fresh-hk-data')
})
