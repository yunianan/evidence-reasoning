interface ChatReply {
  session_id: string;
  reply: string;
  phase: string;
  input_disabled: boolean;
}

export class SessionExpired extends Error {}

async function request(path: string, body?: { session_id: string; text: string }): Promise<ChatReply> {
  const response = await fetch(path, {
    method: 'POST',
    ...(body && {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });
  if (body && response.status === 404) throw new SessionExpired();
  if (!response.ok) throw new Error('会话请求失败');
  return response.json();
}

export function createSession() {
  return request('/v1/session');
}

export function sendMessage(sessionId: string, text: string) {
  return request('/v1/message', { session_id: sessionId, text });
}
