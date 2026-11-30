import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';

const ACCESS_KEY = 'campusconnect_access_token';
const REFRESH_KEY = 'campusconnect_refresh_token';
const SEQ_KEY = 'campusconnect_last_event_seq';

async function setItem(key: string, val: string): Promise<void> {
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    window.localStorage.setItem(key, val);
    return;
  }
  await SecureStore.setItemAsync(key, val);
}

async function getItem(key: string): Promise<string | null> {
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    return window.localStorage.getItem(key);
  }
  return SecureStore.getItemAsync(key);
}

async function removeItem(key: string): Promise<void> {
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    window.localStorage.removeItem(key);
    return;
  }
  await SecureStore.deleteItemAsync(key);
}

export async function saveSession(accessToken: string, refreshToken?: string | null): Promise<void> {
  await setItem(ACCESS_KEY, accessToken);
  if (refreshToken) {
    await setItem(REFRESH_KEY, refreshToken);
  }
}

export async function saveToken(token: string): Promise<void> {
  await setItem(ACCESS_KEY, token);
}

export async function getToken(): Promise<string | null> {
  return getItem(ACCESS_KEY);
}

export async function getRefreshToken(): Promise<string | null> {
  return getItem(REFRESH_KEY);
}

export async function clearToken(): Promise<void> {
  await removeItem(ACCESS_KEY);
  await removeItem(REFRESH_KEY);
  await removeItem(SEQ_KEY);
}

export async function getLastEventSeq(): Promise<number> {
  const v = await getItem(SEQ_KEY);
  return v && /^\d+$/.test(v) ? Number(v) : 0;
}

export async function setLastEventSeq(seq: number): Promise<void> {
  await setItem(SEQ_KEY, String(seq));
}
