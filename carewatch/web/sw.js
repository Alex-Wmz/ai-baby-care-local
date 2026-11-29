self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let data;
  try {
    data = event.data?.json();
  } catch {
    return;
  }
  if (data?.kind !== 'test') return;
  const id = /^[a-f0-9]{32}$/.test(data.alert) ? data.alert : 'manual';
  event.waitUntil(self.registration.showNotification('AI智能看护助手', {
    body: '这是一条手动测试提醒。',
    icon: new URL('icon-192.png', self.registration.scope).href,
    tag: 'carewatch-test-' + id,
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const page = new URL('./#notifications', self.registration.scope).href;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const existing = windows.find(client => new URL(client.url).pathname === '/');
    if (!existing) return self.clients.openWindow(page);
    const updated = await existing.navigate(page);
    return (updated || existing).focus();
  })());
});
