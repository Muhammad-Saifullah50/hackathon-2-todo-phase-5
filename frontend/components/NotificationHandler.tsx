'use client';

import { useEffect } from 'react';

/**
 * Component to handle browser notification registration
 * Registers the service worker and handles push notification subscription
 */
export default function NotificationHandler() {
  useEffect(() => {
    // Register service worker if supported
    if ('serviceWorker' in navigator) {
      const registerServiceWorker = async () => {
        try {
          // Register the service worker
          const registration = await navigator.serviceWorker.register('/sw.js');

          console.log('Service Worker registered with scope:', registration.scope);

          // Check for existing push subscription or create a new one
          if ('PushManager' in window) {
            const subscription = await registration.pushManager.getSubscription();

            if (!subscription) {
              // We would normally subscribe to push notifications here
              // This requires a backend push service (like Firebase Cloud Messaging or a custom solution)
              console.log('No push subscription found. Ready to subscribe when needed.');
            } else {
              console.log('Push subscription already exists:', subscription.endpoint);
            }
          }
        } catch (error) {
          console.error('Service Worker registration failed:', error);
        }
      };

      // Delay registration to avoid conflicts during initial page load
      const timer = setTimeout(registerServiceWorker, 1000);

      return () => clearTimeout(timer);
    }
  }, []);

  return null; // This component doesn't render anything
}