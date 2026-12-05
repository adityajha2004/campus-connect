import { Platform } from 'react-native';
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { apiFetch } from './api';
import { getStoredPushToken, setStoredPushToken } from './storage';

if (Platform.OS !== 'web') {
  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      shouldShowAlert: true,
      shouldPlaySound: true,
      shouldSetBadge: true,
    }),
  });
}

function projectId(): string | undefined {
  const extra = (Constants.expoConfig?.extra || {}) as { eas?: { projectId?: string } };
  return extra.eas?.projectId || (Constants as unknown as { easConfig?: { projectId?: string } }).easConfig?.projectId;
}

export type PushRegistrationResult =
  | { status: 'registered'; token: string }
  | { status: 'unsupported' | 'denied' | 'not-configured' | 'error'; reason: string };

/**
 * Ask for permission (once), obtain the Expo push token and register it with the API.
 * Safe to call on every launch: the server upserts by token.
 */
export async function registerForPushNotifications(): Promise<PushRegistrationResult> {
  if (Platform.OS === 'web') return { status: 'unsupported', reason: 'Push is available in the iOS/Android app.' };
  if (!Device.isDevice) return { status: 'unsupported', reason: 'Push notifications need a physical device.' };
  const pid = projectId();
  if (!pid) return { status: 'not-configured', reason: 'Run `eas init` so the app has an EAS projectId.' };

  try {
    if (Platform.OS === 'android') {
      await Notifications.setNotificationChannelAsync('default', {
        name: 'CampusConnect',
        importance: Notifications.AndroidImportance.HIGH,
        vibrationPattern: [0, 200, 120, 200],
        lightColor: '#4F46E5',
      });
    }
    const existing = await Notifications.getPermissionsAsync();
    let granted = existing.granted;
    if (!granted && existing.canAskAgain) {
      granted = (await Notifications.requestPermissionsAsync()).granted;
    }
    if (!granted) return { status: 'denied', reason: 'Notifications are turned off for CampusConnect in system settings.' };

    const token = (await Notifications.getExpoPushTokenAsync({ projectId: pid })).data;
    await apiFetch('/notifications/push-tokens', {
      method: 'POST',
      body: JSON.stringify({ token, platform: Platform.OS === 'ios' ? 'ios' : 'android' }),
    });
    await setStoredPushToken(token);
    return { status: 'registered', token };
  } catch (e: unknown) {
    return { status: 'error', reason: e instanceof Error ? e.message : 'Could not register for push' };
  }
}

/** Detach this device from the account (called on sign-out). Never throws. */
export async function unregisterPushToken(): Promise<void> {
  try {
    const token = await getStoredPushToken();
    if (!token) return;
    await apiFetch('/notifications/push-tokens', {
      method: 'DELETE',
      body: JSON.stringify({ token }),
      skipAuthRefresh: true,
    });
  } catch {
    // best effort
  } finally {
    await setStoredPushToken(null);
  }
}

/** Route a tapped notification to the relevant screen. */
export function routeForNotificationData(data: Record<string, unknown> | undefined): string | null {
  if (!data) return null;
  if (typeof data.conversationId === 'string') return `/chat/${data.conversationId}`;
  if (typeof data.orderId === 'string') return `/orders/${data.orderId}`;
  if (typeof data.taskId === 'string') return `/tasks/${data.taskId}`;
  return '/notifications';
}
