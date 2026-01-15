import { useState, useEffect, useRef } from 'react';
import { io, Socket } from 'socket.io-client';
import { useQueryClient } from '@tanstack/react-query';

// Define types for our notification system
interface TaskNotification {
  id: string;
  type: 'task_created' | 'task_updated' | 'task_deleted' | 'task_completed' | 'task_reminder';
  title: string;
  message: string;
  taskId?: string;
  userId: string;
  timestamp: string;
  priority?: 'low' | 'normal' | 'high';
  data?: Record<string, any>;
}

interface UseTaskNotificationsOptions {
  userId: string;
  enabled?: boolean;
}

/**
 * Custom hook for handling real-time task notifications via WebSocket
 * Integrates with Dapr pub/sub for real-time updates
 */
export const useTaskNotifications = ({ userId, enabled = true }: UseTaskNotificationsOptions) => {
  const [notifications, setNotifications] = useState<TaskNotification[]>([]);
  const [isConnected, setIsConnected] = useState(false);
  const [isConnecting, setIsConnecting] = useState(true);
  const socketRef = useRef<Socket | null>(null);
  const queryClient = useQueryClient();

  // Initialize WebSocket connection
  useEffect(() => {
    if (!enabled || !userId) {
      return;
    }

    // In a real implementation, we would connect to a WebSocket server that receives
    // notifications from Dapr pub/sub and forwards them to clients
    // For now, we'll simulate the connection

    // In a real Dapr integration, this would connect to a service that subscribes
    // to Dapr pub/sub topics and broadcasts to connected WebSocket clients
    const wsUrl = process.env.NEXT_PUBLIC_WS_URL || 'ws://localhost:8080';

    // For Dapr integration, we'd need a service that:
    // 1. Subscribes to Dapr pub/sub topics (e.g., task-events)
    // 2. Maintains WebSocket connections with clients
    // 3. Forwards relevant events to connected users
    const socket = io(wsUrl, {
      transports: ['websocket'],
      auth: {
        userId,
        token: localStorage.getItem('access_token'), // Include auth if needed
      },
    });

    socketRef.current = socket;

    // Event handlers
    socket.on('connect', () => {
      console.log(`WebSocket connected for user ${userId}`);
      setIsConnected(true);
      setIsConnecting(false);

      // Join user-specific room/channel
      socket.emit('join-user-room', { userId });
    });

    socket.on('disconnect', (reason) => {
      console.log(`WebSocket disconnected for user ${userId}: ${reason}`);
      setIsConnected(false);
      setIsConnecting(false);
    });

    socket.on('connect_error', (error) => {
      console.error(`WebSocket connection error for user ${userId}:`, error);
      setIsConnecting(false);
    });

    // Handle incoming task notifications
    socket.on('task-notification', (notification: TaskNotification) => {
      console.log('Received task notification:', notification);

      // Add to notification list
      setNotifications(prev => [notification, ...prev.slice(0, 49)]); // Keep last 50 notifications

      // Update related queries to reflect changes
      // This will optimistically update the UI without waiting for a refetch
      queryClient.invalidateQueries({ queryKey: ['tasks', userId] });
      queryClient.invalidateQueries({ queryKey: ['task', notification.taskId] });

      // Show browser notification if permitted
      showBrowserNotification(notification);
    });

    // Handle error events
    socket.on('notification-error', (error: { message: string; code?: string }) => {
      console.error('Notification error:', error);
    });

    // Cleanup function
    return () => {
      if (socketRef.current) {
        socketRef.current.emit('leave-user-room', { userId });
        socketRef.current.off(); // Remove all listeners
        socketRef.current.close();
        socketRef.current = null;
      }
      setIsConnected(false);
      setIsConnecting(false);
    };
  }, [userId, enabled, queryClient]);

  // Function to show browser notifications
  const showBrowserNotification = (notification: TaskNotification) => {
    // Check if browser supports notifications
    if ('Notification' in window) {
      // Request permission if not already granted
      if (Notification.permission === 'granted') {
        new Notification(notification.title, {
          body: notification.message,
          icon: '/favicon.ico',
          tag: notification.id,
          requireInteraction: notification.priority === 'high',
        });
      } else if (Notification.permission !== 'denied') {
        Notification.requestPermission().then(permission => {
          if (permission === 'granted') {
            new Notification(notification.title, {
              body: notification.message,
              icon: '/favicon.ico',
              tag: notification.id,
            });
          }
        });
      }
    }
  };

  // Function to manually refresh notifications
  const refreshNotifications = () => {
    // In a real implementation, this might fetch recent notifications from the API
    // For WebSocket-based system, notifications come in real-time
    console.log('Refreshing notifications...');
  };

  // Function to mark notifications as read
  const markAsRead = (notificationIds: string[]) => {
    setNotifications(prev =>
      prev.filter(notification => !notificationIds.includes(notification.id))
    );
  };

  // Function to clear all notifications
  const clearAllNotifications = () => {
    setNotifications([]);
  };

  // Function to subscribe to specific notification types
  const subscribeToTypes = (types: string[]) => {
    if (socketRef.current) {
      socketRef.current.emit('subscribe-to-types', { userId, types });
    }
  };

  // Function to unsubscribe from specific notification types
  const unsubscribeFromTypes = (types: string[]) => {
    if (socketRef.current) {
      socketRef.current.emit('unsubscribe-from-types', { userId, types });
    }
  };

  return {
    notifications,
    isConnected,
    isConnecting,
    refreshNotifications,
    markAsRead,
    clearAllNotifications,
    subscribeToTypes,
    unsubscribeFromTypes,
    // Helper functions
    unreadCount: notifications.length,
    highPriorityNotifications: notifications.filter(n => n.priority === 'high'),
  };
};

// Additional utility functions that might be useful

/**
 * Hook to get the count of unread notifications
 */
export const useUnreadNotificationCount = (userId: string) => {
  const { unreadCount } = useTaskNotifications({ userId });
  return unreadCount;
};

/**
 * Hook to check if user has high priority notifications
 */
export const useHasHighPriorityNotifications = (userId: string) => {
  const { highPriorityNotifications } = useTaskNotifications({ userId });
  return highPriorityNotifications.length > 0;
};

// Example usage in a component:
/*
const TaskNotificationsComponent = ({ userId }) => {
  const {
    notifications,
    isConnected,
    isConnecting,
    markAsRead,
    clearAllNotifications
  } = useTaskNotifications({ userId });

  if (isConnecting) {
    return <div>Connecting to notifications...</div>;
  }

  if (!isConnected) {
    return <div>Not connected to notifications</div>;
  }

  return (
    <div>
      <h3>Notifications ({notifications.length})</h3>
      <button onClick={() => clearAllNotifications()}>
        Clear All
      </button>
      {notifications.map(notification => (
        <div key={notification.id} className="notification-item">
          <h4>{notification.title}</h4>
          <p>{notification.message}</p>
          <small>{new Date(notification.timestamp).toLocaleString()}</small>
          <button onClick={() => markAsRead([notification.id])}>
            Mark as read
          </button>
        </div>
      ))}
    </div>
  );
};
*/