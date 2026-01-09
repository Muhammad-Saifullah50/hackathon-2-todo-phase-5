"use client";

import React, { createContext, useContext, useEffect, useState, useRef, ReactNode } from "react";
import { QueryClient, useQueryClient } from "@tanstack/react-query";
import { useSession } from "@/components/session-provider";
import { authClient } from "@/lib/auth-client";

interface WebSocketContextType {
  isConnected: boolean;
  lastMessage: any;
}

const WebSocketContext = createContext<WebSocketContextType | undefined>(undefined);

export function WebSocketProvider({ children }: { children: ReactNode }) {
  const [isConnected, setIsConnected] = useState(false);
  const [lastMessage, setLastMessage] = useState<any>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const { session } = useSession();
  const reconnectAttemptsRef = useRef(0);
  const maxReconnectAttempts = 5;
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | null>(null);

  // Store query client instance
  const queryClient = useQueryClient();

  // Function to get token and establish WebSocket connection
  const connectWebSocket = () => {
    if (typeof window === "undefined" || !session?.user) return;

    // Get user ID from session
    const user = session.user as { id?: string } | null;
    const userId = user?.id;
    if (!userId) {
      console.warn("No user ID found in session, cannot connect WebSocket");
      return;
    }

    // Get JWT token from auth client
    authClient.token()
      .then(tokenResult => {
        let token: string | null = null;
        if (tokenResult.data?.token) {
          token = tokenResult.data.token;
        } else {
          console.warn("No token available from authClient");
          return;
        }

        if (!token) {
          console.warn("No token available, cannot connect WebSocket");
          return;
        }

        // Determine WebSocket URL based on environment
        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        // Connect to backend server which runs on port 9000
        const backendHost = window.location.hostname === "localhost" ? "localhost:9000" : window.location.host;

        const tokenParam = `?token=${encodeURIComponent(token)}`;
        const wsUrl = `${protocol}//${backendHost}/ws/tasks${tokenParam}`;

        try {
          console.log(`Connecting to WebSocket: ${wsUrl}`);
          const ws = new WebSocket(wsUrl);
          wsRef.current = ws;

          ws.onopen = () => {
            console.log("WebSocket connected");
            setIsConnected(true);
            setLastMessage(null);
            reconnectAttemptsRef.current = 0; // Reset reconnect attempts on successful connection
          };

          ws.onmessage = (event) => {
            try {
              const data = JSON.parse(event.data);
              setLastMessage(data);

              console.log("WebSocket message received:", data);

              // Handle different types of sync events
              if (data.type === "TASK_SYNC") {
                // Use the queryClient stored in the component scope
                handleTaskSyncEvent(data, queryClient);
              }
            } catch (error) {
              console.error("Error parsing WebSocket message:", error);
            }
          };

          ws.onclose = (event) => {
            console.log("WebSocket disconnected:", event.code, event.reason);
            setIsConnected(false);

            // Attempt to reconnect if connection was not closed intentionally
            if (event.code !== 1000) { // 1000 means normal closure
              if (reconnectAttemptsRef.current < maxReconnectAttempts) {
                reconnectAttemptsRef.current++;
                console.log(`Attempting to reconnect... (${reconnectAttemptsRef.current}/${maxReconnectAttempts})`);

                if (reconnectTimeoutRef.current) {
                  clearTimeout(reconnectTimeoutRef.current);
                }

                reconnectTimeoutRef.current = setTimeout(() => {
                  connectWebSocket();
                }, 3000 * reconnectAttemptsRef.current); // Exponential backoff
              } else {
                console.error("Max reconnection attempts reached. Giving up.");
              }
            }
          };

          ws.onerror = (error) => {
            console.error("WebSocket error:", error);
            setIsConnected(false);
          };
        } catch (error) {
          console.error("Failed to create WebSocket connection:", error);
        }
      })
      .catch(error => {
        console.error("Error getting token from authClient:", error);
      });
  };

  // Function to handle task sync events
  const handleTaskSyncEvent = (data: any, qc: QueryClient) => {
    console.log("Handling task sync event:", data);

    const { action, task } = data.data;

    // Use the passed query client to invalidate task-related queries to trigger re-fetch
    // Use Promise.all to invalidate all queries simultaneously for better performance
    Promise.all([
      qc.invalidateQueries({ queryKey: ['tasks'] }),
      qc.invalidateQueries({ queryKey: ['analytics'] }),
      qc.invalidateQueries({ queryKey: ['tags'] }),
      // Add specific task queries if needed
      task?.id ? qc.invalidateQueries({ queryKey: ['task', task.id] }) : Promise.resolve(),
    ]).then(() => {
      console.log("All queries invalidated, UI should update shortly");
    }).catch(error => {
      console.error("Error invalidating queries:", error);
    });

    // Optionally, update specific queries optimistically based on action
    switch (action) {
      case 'create':
        console.log("Task created:", task.id);
        break;
      case 'update':
        console.log("Task updated:", task.id);
        break;
      case 'toggle':
        console.log("Task toggled:", task.id, "was pending:", data.data.was_pending);
        break;
      case 'delete':
        console.log("Task deleted:", task.id);
        break;
      case 'bulk_toggle':
        console.log("Tasks bulk toggled, target status:", data.data.target_status);
        break;
      case 'bulk_delete':
        console.log("Tasks bulk deleted");
        break;
      default:
        console.log("Unknown action:", action);
    }
  };

  // Establish connection when component mounts and session is available
  useEffect(() => {
    let isCancelled = false;

    const initWebSocket = () => {
      if (session?.user && !isCancelled) {
        connectWebSocket();
      }
    };

    initWebSocket();

    return () => {
      isCancelled = true;
      // Cleanup on unmount
      if (wsRef.current) {
        wsRef.current.close(1000, "Component unmounting"); // Normal closure
      }

      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
      }
    };
  }, [session?.user]);


  return (
    <WebSocketContext.Provider value={{ isConnected, lastMessage }}>
      {children}
    </WebSocketContext.Provider>
  );
}

export function useWebSocket() {
  const context = useContext(WebSocketContext);
  if (context === undefined) {
    throw new Error("useWebSocket must be used within a WebSocketProvider");
  }
  return context;
}