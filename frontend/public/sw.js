// Service Worker for handling push notifications

// Install event - caches resources
self.addEventListener('install', (event) => {
  console.log('Service Worker installing.');
  self.skipWaiting(); // Skip waiting to activate immediately
});

// Activate event - cleans up old caches
self.addEventListener('activate', (event) => {
  console.log('Service Worker activating.');
  event.waitUntil(self.clients.claim()); // Take control of all pages
});

// Push event - handles incoming push notifications
self.addEventListener('push', (event) => {
  console.log('Received a push notification:', event);

  if (!event.data) {
    console.log('No data in push message');
    return;
  }

  try {
    const payload = event.data.json();

    const title = payload.title || 'New Reminder';
    const options = {
      body: payload.body || 'You have a new reminder',
      icon: payload.icon || '/favicon.ico',
      badge: payload.badge || '/favicon.ico',
      tag: payload.tag || 'reminder',
      data: payload.data || {},
      actions: payload.actions || []
    };

    // Show the notification
    event.waitUntil(
      self.registration.showNotification(title, options)
    );
  } catch (error) {
    console.error('Error parsing push notification:', error);

    // Fallback notification
    const options = {
      body: 'You have a new reminder',
      icon: '/favicon.ico',
      tag: 'reminder'
    };

    event.waitUntil(
      self.registration.showNotification('New Reminder', options)
    );
  }
});

// Notification click event - handles when user clicks notification
self.addEventListener('notificationclick', (event) => {
  console.log('Notification clicked:', event);

  // Close the notification
  event.notification.close();

  // Determine the URL to open based on notification data
  const urlToOpen = event.notification.data?.url || '/';

  // Open a new window or focus an existing one
  event.waitUntil(
    clients.matchAll({
      type: 'window',
      includeUncontrolled: true
    }).then((clientList) => {
      for (const client of clientList) {
        if (client.url === urlToOpen && 'focus' in client) {
          return client.focus();
        }
      }

      if (clients.openWindow) {
        return clients.openWindow(urlToOpen);
      }
    })
  );
});