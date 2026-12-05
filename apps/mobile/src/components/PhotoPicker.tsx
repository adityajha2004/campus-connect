import React from 'react';
import { Image, Pressable, ScrollView, View } from 'react-native';
import * as ImagePicker from 'expo-image-picker';
import { Ionicons } from '@expo/vector-icons';
import { AppText } from './ui';
import { useTheme } from '../theme/ThemeProvider';

export interface PickedPhoto {
  key: string;
  uri: string;
  mimeType?: string | null;
  remoteId?: string;
}

export async function pickImage(opts: { square?: boolean } = {}): Promise<PickedPhoto | null> {
  const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
  if (!perm.granted && perm.accessPrivileges !== 'limited') return null;
  const res = await ImagePicker.launchImageLibraryAsync({
    mediaTypes: ImagePicker.MediaTypeOptions.Images,
    allowsEditing: true,
    aspect: opts.square ? [1, 1] : [4, 3],
    quality: 0.7,
  });
  if (res.canceled || !res.assets?.[0]) return null;
  const a = res.assets[0];
  return { key: `${Date.now()}-${Math.random()}`, uri: a.uri, mimeType: a.mimeType };
}

export function PhotoStrip({
  photos,
  onAdd,
  onRemove,
  max = 4,
  busy,
}: {
  photos: PickedPhoto[];
  onAdd?: () => void;
  onRemove?: (p: PickedPhoto) => void;
  max?: number;
  busy?: boolean;
}) {
  const t = useTheme();
  const size = 92;
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 12 }}>
      {photos.map((p) => (
        <View key={p.key} style={{ marginRight: 10 }}>
          <Image source={{ uri: p.uri }} style={{ width: size, height: size, borderRadius: 14, backgroundColor: t.colors.surfaceMuted }} />
          {onRemove ? (
            <Pressable
              onPress={() => onRemove(p)}
              hitSlop={8}
              accessibilityLabel="Remove photo"
              style={{ position: 'absolute', top: -6, right: -6, backgroundColor: t.colors.surface, borderRadius: 12 }}
            >
              <Ionicons name="close-circle" size={24} color={t.colors.danger} />
            </Pressable>
          ) : null}
        </View>
      ))}
      {onAdd && photos.length < max ? (
        <Pressable
          onPress={onAdd}
          disabled={busy}
          style={{
            width: size,
            height: size,
            borderRadius: 14,
            borderWidth: 1.5,
            borderStyle: 'dashed',
            borderColor: t.colors.borderStrong,
            alignItems: 'center',
            justifyContent: 'center',
            opacity: busy ? 0.5 : 1,
          }}
        >
          <Ionicons name="camera-outline" size={24} color={t.colors.textMuted} />
          <AppText variant="micro" tone="muted" style={{ marginTop: 4 }}>
            {photos.length}/{max}
          </AppText>
        </Pressable>
      ) : null}
    </ScrollView>
  );
}
