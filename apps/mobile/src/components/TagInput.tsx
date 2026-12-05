import React, { useState } from 'react';
import { Pressable, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { AppText, Row, TextField } from './ui';
import { useTheme } from '../theme/ThemeProvider';

/** Free-form tag entry (skills). Commas or "Enter" commit a tag. */
export function TagInput({
  label,
  values,
  onChange,
  placeholder,
  max = 15,
  testID,
}: {
  label: string;
  values: string[];
  onChange: (v: string[]) => void;
  placeholder?: string;
  max?: number;
  testID?: string;
}) {
  const t = useTheme();
  const [draft, setDraft] = useState('');
  const commit = (raw: string) => {
    const parts = raw.split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
    if (!parts.length) return;
    onChange(Array.from(new Set([...values, ...parts])).slice(0, max));
    setDraft('');
  };
  return (
    <View>
      <TextField
        testID={testID}
        label={label}
        icon="pricetag-outline"
        value={draft}
        placeholder={placeholder}
        autoCapitalize="none"
        onChangeText={(v) => (v.endsWith(',') ? commit(v) : setDraft(v))}
        onSubmitEditing={() => commit(draft)}
        onBlur={() => commit(draft)}
        hint={`${values.length}/${max} · separate with commas`}
      />
      {values.length ? (
        <Row wrap gap={6} style={{ marginTop: -4, marginBottom: 12 }}>
          {values.map((v) => (
            <Pressable
              key={v}
              onPress={() => onChange(values.filter((x) => x !== v))}
              style={{ flexDirection: 'row', alignItems: 'center', gap: 4, backgroundColor: t.colors.primaryLight, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 5 }}
            >
              <AppText variant="caption" tone="brand">
                {v}
              </AppText>
              <Ionicons name="close" size={13} color={t.colors.primary} />
            </Pressable>
          ))}
        </Row>
      ) : null}
    </View>
  );
}
