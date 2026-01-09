/**
 * Custom hook for managing browser notifications
 * Handles permission requests and provides notification functions
 */

import { useState, useEffect } from 'react';
import {
  requestNotificationPermission,
  showNotification,
  supportsNotifications,
  getNotificationPermission,
  showTaskReminderNotification
} from '@/lib/utils/notifications';

interface UseNotificationsReturn {
  permission: NotificationPermission;
  requestPermission: () => Promise<boolean>;
  showNotification: (title: string, body: string) => Promise<void>;
  showTaskReminder: (taskTitle: string, dueDate: Date | string, taskId: string) => Promise<void>;
  isSupported: boolean;
}

export function useNotifications(): UseNotificationsReturn {
  const [permission, setPermission] = useState<NotificationPermission>('default');

  // Initialize permission state
  useEffect(() => {
    if (typeof window !== 'undefined' && supportsNotifications()) {
      setPermission(getNotificationPermission());

      // Listen for permission changes
      const handlePermissionChange = () => {
        setPermission(getNotificationPermission());
      };

      // This is a workaround since there's no native event for permission changes
      // We'll check the permission periodically
      const interval = setInterval(() => {
        if (getNotificationPermission() !== permission) {
          setPermission(getNotificationPermission());
        }
      }, 1000);

      return () => clearInterval(interval);
    }
  }, []);

  const requestPermission = async (): Promise<boolean> => {
    if (typeof window === 'undefined' || !supportsNotifications()) {
      console.warn('Notifications not supported in this browser');
      return false;
    }

    const granted = await requestNotificationPermission();
    if (granted) {
      setPermission('granted');
    } else {
      setPermission('denied');
    }
    return granted;
  };

  const showNotificationWrapper = async (title: string, body: string): Promise<void> => {
    if (typeof window === 'undefined' || !supportsNotifications()) {
      console.warn('Notifications not supported in this browser');
      return;
    }

    if (permission !== 'granted') {
      console.warn('Notifications not permitted');
      return;
    }

    await showNotification({
      title,
      body,
      tag: `notification-${Date.now()}`
    });
  };

  const showTaskReminder = async (
    taskTitle: string,
    dueDate: Date | string,
    taskId: string
  ): Promise<void> => {
    if (typeof window === 'undefined' || !supportsNotifications()) {
      console.warn('Notifications not supported in this browser');
      return;
    }

    if (permission !== 'granted') {
      console.warn('Notifications not permitted');
      return;
    }

    await showTaskReminderNotification(taskTitle, dueDate, taskId);
  };

  return {
    permission,
    requestPermission,
    showNotification: showNotificationWrapper,
    showTaskReminder,
    isSupported: typeof window !== 'undefined' && supportsNotifications()
  };
}