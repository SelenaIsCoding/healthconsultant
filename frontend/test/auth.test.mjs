import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const apiSource = readFileSync(new URL('../src/api.js', import.meta.url), 'utf8')
  .replace('import.meta.env.VITE_API_BASE', '""').replace('export const api', 'const api');

for (const stream of [false, true]) {
  test(`${stream ? 'stream' : 'REST'} preserves authentication error status`, async () => {
    const context = vm.createContext({
      FormData, AbortController, setTimeout, clearTimeout, localStorage: { getItem: () => 'expired-token' },
      fetch: async () => ({ ok: false, status: 401, json: async () => ({ detail: '登录已失效' }) })
    });
    vm.runInContext(`${apiSource}\nglobalThis.client = api;`, context);
    await assert.rejects(
      stream ? context.client.streamMessage('conversation', 'hello', []) : context.client.listConversations(),
      (error) => error.status === 401 && error.message === '登录已失效'
    );
  });
}

import { ref } from "vue";
import { createSession } from "../src/state/session.js";
import { createAttachments } from "../src/state/attachments.js";

test("session cleanup clears private data and invalidates late uploads", async () => {
  let resolveUpload;
  const api = {
    uploadFile: () => new Promise(resolve => { resolveUpload = resolve; }),
    setToken: token => assert.equal(token, "")
  };
  const storage = new Set(["healthconsultant_user", "healthconsultant_conversation"]);
  const attachments = createAttachments(api, () => session.capture(), assert.fail);
  const state = { user: ref({ id: 1 }), messages: ref(["private"]), retryAction: ref(() => {}),
    files: attachments.files, previewFile: attachments.previewFile, selectedIds: attachments.selectedIds };
  const session = createSession(api, { removeItem: key => storage.delete(key) }, state);
  const pending = attachments.uploadFile({name:"synthetic.pdf",size:10});
  session.clear();
  resolveUpload({file:{file_id:"old",status:"needs_confirmation"}});
  await pending;
  assert.equal(storage.size, 0);
  assert.equal(state.user.value, null);
  assert.equal(state.retryAction.value, null);
  assert.deepEqual(state.messages.value, []);
  assert.deepEqual(state.files.value, []);
  assert.equal(state.previewFile.value, null);
});

test("duplicate attachments share selection and confirmation updates the original", async () => {
  const api = {
    uploadFile: async () => ({file:{file_id:"f1",status:"needs_confirmation"}}),
    confirmFile: async () => ({file:{file_id:"f1",status:"ready"}})
  };
  const state = createAttachments(api, () => () => true, assert.fail);
  await state.uploadFile({name:"report.pdf",size:5});
  await state.uploadFile({name:"report.pdf",size:5});
  assert.equal(state.selectedFiles.value.length, 1);
  await state.confirmPreview(true);
  assert.equal(state.files.value[0].status,"ready");
  assert.equal(state.previewFile.value,null);
});

test('authentication request stops waiting after its timeout', async () => {
  const context = vm.createContext({
    FormData, AbortController, clearTimeout,
    setTimeout: (callback) => setTimeout(callback, 5),
    localStorage: { getItem: () => null },
    fetch: async (_url, options) => new Promise((_resolve, reject) => {
      options.signal.addEventListener('abort', () => reject(new Error('aborted')));
    })
  });
  vm.runInContext(`${apiSource}\nglobalThis.client = api;`, context);
  await assert.rejects(context.client.login({ username: 'synthetic-user', password: 'example' }),
    (error) => error.message === '请求超时，请稍后重试');
});
