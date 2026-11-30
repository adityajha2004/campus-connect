import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { Platform } from 'react-native';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { API_BASE, apiFetch, setOnUnauthorizedHandler } from '../services/api';
import {
  clearToken,
  getLastEventSeq,
  getRefreshToken,
  getToken,
  saveSession,
  setLastEventSeq,
} from '../services/storage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, staleTime: 10000 },
  },
});

interface AuthContextValue {
  token: string | null;
  user: any | null;
  loading: boolean;
  realtimeConnected: boolean;
  signInWithToken: (accessToken: string, refreshToken?: string | null) => Promise<void>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AppProviders');
  return ctx;
}

function handleRealtimeEvent(ev: any) {
  const et: string = ev?.eventType || '';
  const payload = ev?.payload || {};
  if (!et || et === 'CONNECTED') return;

  if (et.startsWith('TASK_')) {
    queryClient.invalidateQueries({ queryKey: ['matching-feed'] });
    queryClient.invalidateQueries({ queryKey: ['my-tasks'] });
    if (payload.taskId) queryClient.invalidateQueries({ queryKey: ['task', payload.taskId] });
  }
  if (
    et.startsWith('ORDER_') ||
    et.startsWith('SIMULATED_') ||
    et.startsWith('RESERVATION_') ||
    et.startsWith('COMPLETION_') ||
    et.startsWith('DISPUTE_') ||
    et === 'BOTH_COMMITMENTS_CONFIRMED' ||
    et === 'SETTLEMENT_COMPLETED'
  ) {
    queryClient.invalidateQueries({ queryKey: ['orders'] });
    queryClient.invalidateQueries({ queryKey: ['balance'] });
    queryClient.invalidateQueries({ queryKey: ['transactions'] });
    queryClient.invalidateQueries({ queryKey: ['conversations'] });
    if (payload.orderId) {
      queryClient.invalidateQueries({ queryKey: ['order', payload.orderId] });
      queryClient.invalidateQueries({ queryKey: ['order-summary', payload.orderId] });
      queryClient.invalidateQueries({ queryKey: ['order-dispute', payload.orderId] });
    }
  }
  if (et === 'CHAT_MESSAGE_CREATED' || et === 'NEW_MESSAGE') {
    queryClient.invalidateQueries({ queryKey: ['conversations'] });
    if (payload.conversationId) {
      queryClient.invalidateQueries({ queryKey: ['messages', payload.conversationId] });
    }
  }
  if (et === 'VERIFICATION_UPDATED' || et === 'REVIEW_RECEIVED') {
    queryClient.invalidateQueries({ queryKey: ['me'] });
    queryClient.invalidateQueries({ queryKey: ['reputation'] });
  }
  queryClient.invalidateQueries({ queryKey: ['notifications'] });
}

export function AppProviders({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [realtimeConnected, setRealtimeConnected] = useState(false);
  const esRef = useRef<any>(null);

  const resetLocalSessionState = useCallback(async () => {
    if (esRef.current) {
      try {
        esRef.current.close?.();
      } catch {}
      esRef.current = null;
    }
    setRealtimeConnected(false);
    setToken(null);
    setUser(null);
    queryClient.clear();
  }, []);

  const refreshUser = useCallback(async () => {
    try {
      const me = await apiFetch('/users/me');
      setUser(me);
    } catch {
      setUser(null);
    }
  }, []);

  useEffect(() => {
    setOnUnauthorizedHandler(() => {
      resetLocalSessionState();
    });
    return () => setOnUnauthorizedHandler(null);
  }, [resetLocalSessionState]);

  useEffect(() => {
    (async () => {
      const t = await getToken();
      if (t) {
        setToken(t);
        await refreshUser();
      }
      setLoading(false);
    })();
  }, [refreshUser]);

  // Authorized realtime SSE subscription + catchup reconnect loop
  useEffect(() => {
    if (!token || !user?.id) return;
    let cancelled = false;
    let pollTimer: any = null;
    let reconnectTimer: any = null;

    const syncCatchup = async () => {
      try {
        const lastSeq = await getLastEventSeq();
        const res = await apiFetch<{ items: any[]; latestSequenceNo: number }>(
          `/realtime/events/catchup?sinceSeq=${lastSeq}`,
        );
        for (const ev of res.items || []) {
          handleRealtimeEvent(ev);
        }
        if (res.latestSequenceNo > lastSeq) {
          await setLastEventSeq(res.latestSequenceNo);
        }
      } catch {}
    };

    const connectSse = async () => {
      if (cancelled) return;
      const latestToken = await getToken();
      if (!latestToken) return;
      const sinceSeq = await getLastEventSeq();

      if (Platform.OS === 'web' && typeof EventSource !== 'undefined') {
        let ticket = '';
        try {
          const ticketRes = await apiFetch<{ ticket: string }>('/realtime/ticket', { method: 'POST' });
          ticket = ticketRes.ticket;
        } catch {
          if (!cancelled) {
            reconnectTimer = setTimeout(() => {
              syncCatchup().then(connectSse);
            }, 3000);
          }
          return;
        }
        const url = `${API_BASE}/realtime/events?ticket=${encodeURIComponent(ticket)}&sinceSeq=${sinceSeq}`;
        const es = new EventSource(url);
        esRef.current = es;
        es.onopen = () => {
          if (!cancelled) setRealtimeConnected(true);
        };
        es.onmessage = async (msg) => {
          try {
            const ev = JSON.parse(msg.data);
            if (typeof ev?.sequenceNo === 'number') {
              await setLastEventSeq(ev.sequenceNo);
            }
            handleRealtimeEvent(ev);
          } catch {}
        };
        es.onerror = () => {
          setRealtimeConnected(false);
          es.close();
          if (!cancelled) {
            reconnectTimer = setTimeout(() => {
              syncCatchup().then(connectSse);
            }, 3000);
          }
        };
      } else {
        // Bounded network-aware catchup fallback for React Native environments without EventSource
        await syncCatchup();
        setRealtimeConnected(true);
        pollTimer = setInterval(syncCatchup, 5000);
      }
    };

    connectSse();

    return () => {
      cancelled = true;
      setRealtimeConnected(false);
      if (pollTimer) clearInterval(pollTimer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (esRef.current) {
        try {
          esRef.current.close?.();
        } catch {}
        esRef.current = null;
      }
    };
  }, [token, user?.id]);

  const signInWithToken = async (accessToken: string, refreshToken?: string | null) => {
    queryClient.clear();
    await saveSession(accessToken, refreshToken);
    setToken(accessToken);
    await refreshUser();
  };

  const signOut = async () => {
    try {
      const rt = await getRefreshToken();
      await apiFetch('/auth/logout', {
        method: 'POST',
        body: JSON.stringify({ refreshToken: rt || undefined }),
        skipAuthRefresh: true,
      });
    } catch {}
    await clearToken();
    await resetLocalSessionState();
  };

  return (
    <QueryClientProvider client={queryClient}>
      <AuthContext.Provider value={{ token, user, loading, realtimeConnected, signInWithToken, signOut, refreshUser }}>
        {children}
      </AuthContext.Provider>
    </QueryClientProvider>
  );
}
