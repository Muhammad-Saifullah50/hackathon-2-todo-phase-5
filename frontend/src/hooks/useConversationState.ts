import { useState, useEffect, useCallback } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';

// Define types for conversation state management
export interface Message {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: string;
}

export interface Conversation {
  id: string;
  user_id: string;
  title: string | null;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationWithMessages extends Conversation {
  messages: Message[];
}

export interface ConversationCreateRequest {
  title?: string;
}

export interface MessageCreateRequest {
  content: string;
  role: 'user' | 'assistant';
}

export interface ConversationUpdateRequest {
  title: string;
}

// API configuration
const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';

/**
 * Custom hook for managing conversation state via Dapr integration
 * Integrates with backend conversation API that uses Dapr state management
 */
export const useConversationState = (userId: string) => {
  const queryClient = useQueryClient();
  const [currentConversation, setCurrentConversation] = useState<ConversationWithMessages | null>(null);
  const [isSending, setIsSending] = useState(false);

  // Fetch conversation by ID
  const getConversation = useCallback(async (conversationId: string): Promise<ConversationWithMessages | null> => {
    try {
      const response = await fetch(`${API_URL}/api/v1/conversations/${conversationId}?user_id=${userId}`);
      if (!response.ok) {
        throw new Error(`Failed to fetch conversation: ${response.statusText}`);
      }
      return await response.json();
    } catch (error) {
      console.error('Error fetching conversation:', error);
      throw error;
    }
  }, [userId]);

  // Create a new conversation
  const createConversationMutation = useMutation({
    mutationFn: async (data: ConversationCreateRequest) => {
      const response = await fetch(`${API_URL}/api/v1/conversations?user_id=${userId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      });
      if (!response.ok) {
        throw new Error(`Failed to create conversation: ${response.statusText}`);
      }
      return await response.json();
    },
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['conversations', userId] });
      console.log('Conversation created:', data.id);
    },
    onError: (error) => {
      console.error('Error creating conversation:', error);
    },
  });

  // Update conversation title
  const updateTitleMutation = useMutation({
    mutationFn: async ({ conversationId, title }: { conversationId: string; title: string }) => {
      const response = await fetch(
        `${API_URL}/api/v1/conversations/${conversationId}/title?user_id=${userId}`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title }),
        }
      );
      if (!response.ok) {
        throw new Error(`Failed to update conversation: ${response.statusText}`);
      }
      return await response.json();
    },
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['conversations', variables.conversationId] });
      queryClient.invalidateQueries({ queryKey: ['conversations', userId] });
      if (currentConversation && currentConversation.id === variables.conversationId) {
        setCurrentConversation(prev => prev ? { ...prev, title: variables.title } : null);
      }
    },
    onError: (error) => {
      console.error('Error updating conversation title:', error);
    },
  });

  // Add message to conversation
  const addMessageMutation = useMutation({
    mutationFn: async ({ conversationId, content, role }: { conversationId: string; content: string; role: 'user' | 'assistant' }) => {
      const response = await fetch(
        `${API_URL}/api/v1/conversations/${conversationId}/messages?user_id=${userId}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content, role }),
        }
      );
      if (!response.ok) {
        throw new Error(`Failed to add message: ${response.statusText}`);
      }
      return await response.json();
    },
    onMutate: async ({ conversationId, content, role }) => {
      // Cancel outgoing queries
      await queryClient.cancelQueries({ queryKey: ['conversation', conversationId] });

      // Snapshot previous state
      const previousConversation = queryClient.getQueryData<ConversationWithMessages>(
        ['conversation', conversationId]
      );

      // Optimistically update the conversation
      const newMessage: Message = {
        id: `temp-${Date.now()}`,
        role,
        content,
        timestamp: new Date().toISOString(),
      };

      queryClient.setQueryData<ConversationWithMessages>(
        ['conversation', conversationId],
        (old) =>
          old
            ? { ...old, messages: [...old.messages, newMessage] }
            : null
      );

      if (currentConversation && currentConversation.id === conversationId) {
        setCurrentConversation(prev =>
          prev ? { ...prev, messages: [...prev.messages, newMessage] } : null
        );
      }

      return { previousConversation };
    },
    onError: (error, variables, context) => {
      // Rollback on error
      if (context?.previousConversation) {
        queryClient.setQueryData(
          ['conversation', variables.conversationId],
          context.previousConversation
        );
      }
      console.error('Error adding message:', error);
    },
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['conversation', variables.conversationId] });
      queryClient.invalidateQueries({ queryKey: ['conversations', userId] });
    },
    onSettled: () => {
      setIsSending(false);
    },
  });

  // Delete conversation
  const deleteConversationMutation = useMutation({
    mutationFn: async (conversationId: string) => {
      const response = await fetch(
        `${API_URL}/api/v1/conversations/${conversationId}?user_id=${userId}`,
        {
          method: 'DELETE',
        }
      );
      if (!response.ok && response.status !== 204) {
        throw new Error(`Failed to delete conversation: ${response.statusText}`);
      }
      return conversationId;
    },
    onSuccess: (deletedId) => {
      queryClient.invalidateQueries({ queryKey: ['conversations', userId] });
      if (currentConversation && currentConversation.id === deletedId) {
        setCurrentConversation(null);
      }
    },
    onError: (error) => {
      console.error('Error deleting conversation:', error);
    },
  });

  // Load conversation into current view
  const loadConversation = useCallback(
    async (conversationId: string) => {
      setIsSending(false);
      const data = await getConversation(conversationId);
      if (data) {
        setCurrentConversation(data);
      }
    },
    [getConversation]
  );

  // Clear current conversation
  const clearConversation = useCallback(() => {
    setCurrentConversation(null);
  }, []);

  // Send a new message
  const sendMessage = useCallback(
    async (content: string, role: 'user' | 'assistant' = 'user') => {
      if (!currentConversation || !content.trim() || isSending) {
        return;
      }

      setIsSending(true);
      addMessageMutation.mutate({
        conversationId: currentConversation.id,
        content: content.trim(),
        role,
      });
    },
    [currentConversation, isSending, addMessageMutation]
  );

  // Auto-save conversation state changes
  useEffect(() => {
    if (!currentConversation) {
      return;
    }

    // In a real Dapr integration, we might periodically sync state
    // or use optimistic updates with confirmation
    const syncInterval = setInterval(() => {
      // Refresh conversation to check for updates from other clients
      if (currentConversation.id) {
        getConversation(currentConversation.id).then(data => {
          if (data && data.updated_at !== currentConversation.updated_at) {
            // Update local state if remote has newer changes
            setCurrentConversation(data);
          }
        }).catch(console.error);
      }
    }, 30000); // Check for updates every 30 seconds

    return () => clearInterval(syncInterval);
  }, [currentConversation, getConversation]);

  return {
    // State
    currentConversation,
    isSending,
    isLoading: createConversationMutation.isPending || updateTitleMutation.isPending,

    // Conversation operations
    createConversation: createConversationMutation.mutate,
    updateTitle: updateTitleMutation.mutate,
    addMessage: addMessageMutation.mutate,
    deleteConversation: deleteConversationMutation.mutate,

    // Helper functions
    loadConversation,
    clearConversation,
    sendMessage,

    // Error states
    createError: createConversationMutation.error,
    updateError: updateTitleMutation.error,
    addError: addMessageMutation.error,
    deleteError: deleteConversationMutation.error,
  };
};

/**
 * Hook to fetch list of conversations for a user
 */
export const useConversations = (userId: string) => {
  return useQuery({
    queryKey: ['conversations', userId],
    queryFn: async () => {
      if (!userId) return [];

      try {
        const response = await fetch(`${API_URL}/api/v1/conversations?user_id=${userId}`);
        if (!response.ok) {
          throw new Error(`Failed to fetch conversations: ${response.statusText}`);
        }
        return await response.json();
      } catch (error) {
        console.error('Error fetching conversations:', error);
        throw error;
      }
    },
    enabled: !!userId,
    staleTime: 5 * 60 * 1000, // 5 minutes
  });
};

/**
 * Hook to fetch a single conversation by ID
 */
export const useConversation = (conversationId: string, userId: string) => {
  return useQuery({
    queryKey: ['conversation', conversationId, userId],
    queryFn: async () => {
      if (!conversationId || !userId) return null;

      try {
        const response = await fetch(
          `${API_URL}/api/v1/conversations/${conversationId}?user_id=${userId}`
        );
        if (!response.ok) {
          throw new Error(`Failed to fetch conversation: ${response.statusText}`);
        }
        return await response.json();
      } catch (error) {
        console.error('Error fetching conversation:', error);
        throw error;
      }
    },
    enabled: !!conversationId && !!userId,
    staleTime: 2 * 60 * 1000, // 2 minutes for current conversation
  });
};
