import React, { createContext, useContext, useEffect, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { clearToken, getToken, saveToken } from '../services/storage';
import { apiFetch } from '../services/api';

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 15000 } },
});

interface AuthContextValue {
  token: string | null;
  user: any | null;
  loading: boolean;
  signInWithToken: (t: string) => Promise<void>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AppProviders');
  return ctx;
}

export function AppProviders({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshUser = async () => {
    try {
      const me = await apiFetch('/users/me');
      setUser(me);
    } catch {
      setUser(null);
    }
  };

  useEffect(() => {
    (async () => {
      const t = await getToken();
      if (t) {
        setToken(t);
        await refreshUser();
      }
      setLoading(false);
    })();
  }, []);

  const signInWithToken = async (t: string) => {
    await saveToken(t);
    setToken(t);
    await refreshUser();
  };

  const signOut = async () => {
    await clearToken();
    setToken(null);
    setUser(null);
    queryClient.clear();
  };

  return (
    <QueryClientProvider client={queryClient}>
      <AuthContext.Provider value={{ token, user, loading, signInWithToken, signOut, refreshUser }}>
        {children}
      </AuthContext.Provider>
    </QueryClientProvider>
  );
}
