import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { router } from 'expo-router';
import { BRANDING, THEME_TOKENS } from '@campus-connect/config';

export default function WelcomeScreen() {
  return (
    <View style={styles.container}>
      <Text style={styles.brand}>{BRANDING.appName}</Text>
      <Text style={styles.tagline}>{BRANDING.tagline}</Text>

      <View style={styles.noticeBox}>
        <Text style={styles.noticeTitle}>Private Invitation-Only Prototype</Text>
        <Text style={styles.noticeBody}>
          • Fictional colleges &amp; synthetic student verification only.{'\n'}
          • All INR balances, deposits &amp; settlements are 100% simulated (non-redeemable).{'\n'}
          • Remote legitimate student services only.
        </Text>
      </View>

      <Pressable testID="welcome-login-btn" style={styles.primaryBtn} onPress={() => router.push('/(auth)/login')}>
        <Text style={styles.primaryBtnText}>Sign In to Existing Account</Text>
      </Pressable>

      <Pressable testID="welcome-register-btn" style={styles.secondaryBtn} onPress={() => router.push('/(auth)/register')}>
        <Text style={styles.secondaryBtnText}>Register with Invite Code</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: THEME_TOKENS.colors.background },
  brand: { fontSize: 32, fontWeight: '800', color: THEME_TOKENS.colors.primary, textAlign: 'center' },
  tagline: { fontSize: 14, color: THEME_TOKENS.colors.textSecondary, textAlign: 'center', marginTop: 6, marginBottom: 24 },
  noticeBox: {
    backgroundColor: THEME_TOKENS.colors.primaryLight,
    borderRadius: 12,
    padding: 16,
    marginBottom: 24,
    borderWidth: 1,
    borderColor: '#C7D2FE',
  },
  noticeTitle: { fontSize: 14, fontWeight: '700', color: THEME_TOKENS.colors.primaryDark, marginBottom: 6 },
  noticeBody: { fontSize: 12, color: THEME_TOKENS.colors.textPrimary, lineHeight: 19 },
  primaryBtn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 14, borderRadius: 10, alignItems: 'center', marginBottom: 12 },
  primaryBtnText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  secondaryBtn: {
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: THEME_TOKENS.colors.primary,
    padding: 14,
    borderRadius: 10,
    alignItems: 'center',
  },
  secondaryBtnText: { color: THEME_TOKENS.colors.primary, fontWeight: '700', fontSize: 15 },
});
