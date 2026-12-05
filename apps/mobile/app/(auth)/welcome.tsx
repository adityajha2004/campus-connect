import React from 'react';
import { View } from 'react-native';
import { router } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { SafeAreaView } from 'react-native-safe-area-context';
import { BRANDING } from '@campus-connect/config';
import { AppText, Button, Row } from '../../src/components/ui';
import { useTheme } from '../../src/theme/ThemeProvider';

const FEATURES: Array<{ icon: React.ComponentProps<typeof Ionicons>['name']; title: string; body: string }> = [
  { icon: 'shield-checkmark', title: 'Verified students only', body: 'Every member is verified with their college.' },
  { icon: 'pricetags', title: 'You set the price', body: 'Post a request, raise the offer if you need it sooner.' },
  { icon: 'lock-closed', title: 'Protected bookings', body: 'Both sides commit before work starts — disputes are reviewed.' },
];

export default function WelcomeScreen() {
  const t = useTheme();
  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: t.colors.background }}>
      <View style={{ flex: 1, padding: 24, justifyContent: 'space-between' }}>
        <View style={{ marginTop: 32 }}>
          <View
            style={{
              width: 64,
              height: 64,
              borderRadius: 20,
              backgroundColor: t.colors.primary,
              alignItems: 'center',
              justifyContent: 'center',
              marginBottom: 22,
              ...t.shadow,
            }}
          >
            <Ionicons name="school" size={34} color={t.colors.onPrimary} />
          </View>
          <AppText variant="display">{BRANDING.appName}</AppText>
          <AppText variant="body" tone="secondary" style={{ marginTop: 8, fontSize: 17, lineHeight: 24 }}>
            {BRANDING.tagline}
          </AppText>
          <View style={{ marginTop: 36, gap: 18 }}>
            {FEATURES.map((f) => (
              <Row key={f.title} gap={14} style={{ alignItems: 'flex-start' }}>
                <View style={{ width: 40, height: 40, borderRadius: 12, backgroundColor: t.colors.primaryLight, alignItems: 'center', justifyContent: 'center' }}>
                  <Ionicons name={f.icon} size={20} color={t.colors.primary} />
                </View>
                <View style={{ flex: 1 }}>
                  <AppText variant="bodyStrong">{f.title}</AppText>
                  <AppText variant="caption" tone="muted" style={{ marginTop: 2 }}>
                    {f.body}
                  </AppText>
                </View>
              </Row>
            ))}
          </View>
        </View>
        <View style={{ gap: 10 }}>
          <Button testID="welcome-register-btn" title="Create account" size="lg" onPress={() => router.push('/(auth)/register')} full />
          <Button testID="welcome-login-btn" title="I already have an account" variant="secondary" size="lg" onPress={() => router.push('/(auth)/login')} full />
          {process.env.EXPO_PUBLIC_DEMO_MODE === 'true' ? (
            <AppText variant="micro" tone="muted" style={{ textAlign: 'center', marginTop: 6 }}>
              {BRANDING.demoBannerText}
            </AppText>
          ) : null}
        </View>
      </View>
    </SafeAreaView>
  );
}
