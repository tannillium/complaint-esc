// Thin wrappers over the FastAPI endpoints. Every call throws an Error with a
// readable message, so screens can show "what went wrong" instead of a blank.

async function request(path, options = {}) {
  let res
  try {
    res = await fetch(path, {
      headers: options.body ? { 'Content-Type': 'application/json' } : undefined,
      ...options,
    })
  } catch {
    throw new Error("Can't reach the ComplaintEsc API. Is it running on port 8000?")
  }
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* body was not JSON */
    }
    const text = typeof detail === 'string' ? detail.replace(/\.$/, '').replace(/^./, (c) => c.toUpperCase()) : JSON.stringify(detail)
    throw new Error(`${text}. Server error code ${res.status}.`)
  }
  return res.json()
}

const post = (path, body) => request(path, { method: 'POST', body: body && JSON.stringify(body) })

export const api = {
  tickets: () => request('/api/tickets?limit=500'),
  ticket: (id) => request(`/api/tickets/${id}`),
  trends: ({ group, bucket, days }) => request(`/api/trends?group=${group}&bucket=${bucket}&days=${days}`),
  alerts: (status = 'open') => request(`/api/alerts?status=${status}`),
  acknowledge: (id) => post(`/api/alerts/${id}/acknowledge`),
  resolve: (id) => post(`/api/alerts/${id}/resolve`),
  settings: () => request('/api/settings'),
  setThreshold: (value) =>
    request('/api/settings/alert-threshold', { method: 'PUT', body: JSON.stringify({ value }) }),
  modelReport: () => request('/api/model-report'),
  feedback: (body) => post('/api/feedback', body),
  // The chatbot's side, used only by the Test chat page. The dev server signs these.
  ticketCreated: (body) => post('/webhooks/ticket-created', body),
  messageReceived: (body) => post('/webhooks/message-received', body),
  ticketClosed: (body) => post('/webhooks/ticket-closed', body),
}
