import React from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useAuth } from '../../src/providers/AppProviders';
import { apiFetch } from '../../src/services/api';
import { THEME_TOKENS, formatPaiseToInr } from '@campus-connect/config';

export default function ProfileScreen() {
  const { user, signOut, refreshUser } = useAuth();

  const verifyDemo = async () => {
    await apiFetch('/verification/submit', { method: 'POST', body: JSON.stringify({ method: 'DEMO_SYNTHETIC' }) });
    await refreshUser();
  };

  if (!user) return <View style={styles.container}><Text>Please sign in to view your profile.</Text></View>;

  return (
    <ScrollView style={styles.container}>
      <View style={styles.card}>
        <Text style={styles.name}>{user.displayName}</Text>
        <Text style={styles.meta}>{user.collegeName}</Text>
        <Text style={styles.badge}>Verification: {user.verificationStatus}</Text>
        {user.verificationStatus !== 'VERIFIED' && (
          <Pressable style={styles.btn} onPress={verifyDemo}>
            <Text style={styles.btnText}>Complete Demo Verification</Text>
          </Pressable>
        )}
      </View>
      <View style={styles.card}>
        <Text style={styles.label}>Simulated Available Balance (Non-Redeemable)</Text>
        <Text style={styles.balance}>{formatPaiseToInr(user.simulatedBalancePaise || 0)}</Text>
        <Text style={styles.meta}>Overall Rating: {user.overallRating || 'New'} ({user.overallReviewCount || 0} reviews) • Completed: {user.completedOrdersCount || 0}</Text>
      </View>
      <Pressable style={[styles.btn, { backgroundColor: THEME_TOKENS.colors.danger }]} onPress={signOut}>
        <Text style={styles.btnText}>Sign Out</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: THEME_TOKENS.colors.background, padding: 14 },
  card: { backgroundColor: '#fff', padding: 16, borderRadius: 12, marginBottom: 12, borderWidth: 1, borderColor: THEME_TOKENS.colors.border },
  name: { fontSize: 20, fontWeight: '800', color: THEME_TOKENS.colors.textPrimary },
  meta: { fontSize: 13, color: THEME_TOKENS.colors.textSecondary, marginTop: 4 },
  badge: { marginTop: 8, fontWeight: '700', color: THEME_TOKENS.colors.primary },
  label: { fontSize: 12, color: THEME_TOKENS.colors.textMuted },
  balance: { fontSize: 28, fontWeight: '800', color: THEME_TOKENS.colors.success, marginVertical: 6 },
  btn: { backgroundColor: THEME_TOKENS.colors.primary, padding: 12, borderRadius: 10, alignItems: 'center', marginTop: 10 },
  btnText: { color: '#fff', fontWeight: '700' },
});
