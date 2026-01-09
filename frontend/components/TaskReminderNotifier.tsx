'use client';

import { useEffect, useRef } from 'react';
import { useTasks } from '@/hooks/useTasks';
import { useNotifications } from '@/hooks/useNotifications';
import { useWebSocket } from '@/components/providers/websocket-provider';
import { format } from 'date-fns';

/**
 * Component that monitors tasks and shows browser notifications for due tasks
 * Checks for tasks that are due soon and triggers notifications
 */
export default function TaskReminderNotifier() {
  const { tasks } = useTasks();
  const { showTaskReminder, requestPermission } = useNotifications();
  const { lastMessage } = useWebSocket(); // Get WebSocket messages
  const notifiedTasksRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    // Request notification permission when component mounts
    requestPermission();
  }, [requestPermission]);

  // Listen for WebSocket messages that might contain notification events
  useEffect(() => {
    if (lastMessage) {
      console.log('Received WebSocket message:', lastMessage);

      // Check if this is a notification event
      if (lastMessage.type === 'NOTIFICATION_DELIVERED' || lastMessage.type === 'REMINDER_EVENT') {
        const { task_id, data } = lastMessage.data || {};

        if (task_id && data) {
          // Show notification for the reminder
          showTaskReminder(
            data.task_title || 'Task Reminder',
            data.task_description || 'A task is due soon',
            task_id
          );
        }
      }
    }
  }, [lastMessage, showTaskReminder]);

  useEffect(() => {
    if (!tasks?.data?.tasks || tasks.data.tasks.length === 0) return;

    // Check each task for upcoming due dates
    const now = new Date();
    const soonThreshold = new Date(now.getTime() + 5 * 60000); // 5 minutes from now

    tasks.data.tasks.forEach((task: any) => {
      // Skip if already notified
      if (notifiedTasksRef.current.has(task.id)) return;

      // Check if task has a due date and is pending
      if (task.due_date && task.status === 'pending') {
        const dueDate = new Date(task.due_date);

        // Check if due date is within the threshold (soon to be due)
        if (dueDate > now && dueDate <= soonThreshold) {
          // Show notification
          showTaskReminder(
            task.title,
            format(dueDate, "MMM d, yyyy 'at' h:mm a"),
            task.id
          );

          // Mark as notified to avoid duplicate notifications
          notifiedTasksRef.current.add(task.id);
        }
      }
    });

    // Clean up old task IDs when tasks change
    const currentTaskIds = new Set(tasks.data.tasks.map((task: any) => task.id));
    const notifiedTaskIds = notifiedTasksRef.current;
    for (const taskId of notifiedTaskIds) {
      if (!currentTaskIds.has(taskId)) {
        notifiedTaskIds.delete(taskId);
      }
    }
  }, [tasks, showTaskReminder]);

  return null; // This component doesn't render anything
}