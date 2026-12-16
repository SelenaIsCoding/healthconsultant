import test from 'node:test'
import assert from 'node:assert/strict'
import { draftSession } from '../src/state/creator.js'

test('abandoning an in-flight preview deletes only the late draft', async () => {
  const calls = []
  let finish
  const session = draftSession(async (path, method) => {
    calls.push([path, method])
    if (method === 'POST') return new Promise(resolve => { finish = resolve })
  })
  const pending = session.prepare({})
  await session.cancel()
  finish({id:'late'})
  assert.equal(await pending, null)
  assert.deepEqual(calls, [['skill-drafts','POST'], ['skill-drafts/late','DELETE']])
})

test('weekly review edits reuse a draft and cancellation after publication is inert', async () => {
  const calls = []
  const session = draftSession(async (path, method, body, key) => {
    calls.push({path, method, body, key})
    return {id:'weekly', preview_digest:'digest', expected_revision:1}
  }, () => 'request-key')
  await session.prepare({template:'weekly-review'})
  await session.prepare({template:'checklist'})
  await session.publish({skill_run_id:'run', skill_revision:2})
  await session.cancel()
  assert.deepEqual(calls.map(c=>c.method), ['POST','PUT','POST'])
  assert.equal(calls[2].key, 'request-key')
  assert.equal(calls[2].body.skill_run_id, 'run')
  assert.equal(calls[2].body.preview_digest, 'digest')
})
