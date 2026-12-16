// Keep the preview, draft ID and idempotency key together for retries.
export function draftSession(request, newKey = () => crypto.randomUUID()) {
  let current = null
  let key
  let closed = false
  let publishing = false

  async function discard(id) {
    try {
      await request('skill-drafts/' + id, 'DELETE')
    } catch (error) {
      if (error.status !== 404) throw error
    }
  }

  return {
    async prepare(data) {
      if (closed) return null
      const path = current ? 'skill-drafts/' + current.id : 'skill-drafts'
      const preview = await request(path, current ? 'PUT' : 'POST', data)
      if (closed) {
        await discard(preview.id)
        return null
      }
      current = preview
      key = newKey()
      return preview
    },
    async publish(linked) {
      if (closed || !current || publishing) return
      publishing = true
      const { id, expected_revision, preview_digest } = current
      try {
        await request('skill-drafts/' + id + '/publish', 'POST',
          { expected_revision, preview_digest, ...linked }, key)
        current = null
        closed = true
      } finally {
        publishing = false
        if (closed && current) await discard(id)
      }
    },
    async cancel() {
      closed = true
      if (current && !publishing) {
        await discard(current.id)
        current = null
      }
    }
  }
}
