import React, { useEffect, useRef } from 'react';
import {
  ActivityIndicator,
  Animated,
  Image,
  Platform,
  Pressable,
  type PressableProps,
  RefreshControl,
  ScrollView,
  type ScrollViewProps,
  Text,
  TextInput,
  type TextInputProps,
  type TextStyle,
  View,
  type ViewStyle,
  type StyleProp,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { SafeAreaView } from 'react-native-safe-area-context';
import { labelFor } from '@campus-connect/config';
import { useStyles, useTheme, type AppTheme } from '../theme/ThemeProvider';
import { initials } from '../lib/format';

export type IconName = React.ComponentProps<typeof Ionicons>['name'];

/* ----------------------------------------------------------------------------
 * Layout
 * ------------------------------------------------------------------------- */

export function Screen({
  children,
  scroll = true,
  refreshing,
  onRefresh,
  padded = true,
  edges = ['bottom'],
  contentStyle,
  ...rest
}: {
  children: React.ReactNode;
  scroll?: boolean;
  refreshing?: boolean;
  onRefresh?: () => void;
  padded?: boolean;
  edges?: Array<'top' | 'bottom' | 'left' | 'right'>;
  contentStyle?: StyleProp<ViewStyle>;
} & ScrollViewProps) {
  const t = useTheme();
  const pad = padded ? t.spacing.lg : 0;
  return (
    <SafeAreaView edges={edges} style={{ flex: 1, backgroundColor: t.colors.background }}>
      {scroll ? (
        <ScrollView
          keyboardShouldPersistTaps="handled"
          contentContainerStyle={[{ padding: pad, paddingBottom: pad + 24 }, contentStyle]}
          refreshControl={
            onRefresh ? (
              <RefreshControl refreshing={!!refreshing} onRefresh={onRefresh} tintColor={t.colors.primary} colors={[t.colors.primary]} />
            ) : undefined
          }
          {...rest}
        >
          {children}
        </ScrollView>
      ) : (
        <View style={[{ flex: 1, padding: pad }, contentStyle]}>{children}</View>
      )}
    </SafeAreaView>
  );
}

export function Row({ children, gap = 8, style, wrap }: { children: React.ReactNode; gap?: number; style?: StyleProp<ViewStyle>; wrap?: boolean }) {
  return <View style={[{ flexDirection: 'row', alignItems: 'center', gap, flexWrap: wrap ? 'wrap' : 'nowrap' }, style]}>{children}</View>;
}

export function Spacer({ size = 12 }: { size?: number }) {
  return <View style={{ height: size, width: size }} />;
}

/* ----------------------------------------------------------------------------
 * Typography
 * ------------------------------------------------------------------------- */

type TextVariant = 'display' | 'title' | 'heading' | 'body' | 'bodyStrong' | 'caption' | 'micro';
type TextTone = 'primary' | 'secondary' | 'muted' | 'brand' | 'success' | 'warning' | 'danger' | 'inverse';

export function AppText({
  variant = 'body',
  tone = 'primary',
  style,
  children,
  ...rest
}: { variant?: TextVariant; tone?: TextTone; style?: StyleProp<TextStyle>; children: React.ReactNode } & React.ComponentProps<typeof Text>) {
  const t = useTheme();
  const color = {
    primary: t.colors.textPrimary,
    secondary: t.colors.textSecondary,
    muted: t.colors.textMuted,
    brand: t.colors.primary,
    success: t.colors.success,
    warning: t.colors.warning,
    danger: t.colors.danger,
    inverse: t.colors.onPrimary,
  }[tone];
  return (
    <Text style={[t.type[variant] as TextStyle, { color }, style]} {...rest}>
      {children}
    </Text>
  );
}

/* ----------------------------------------------------------------------------
 * Surfaces
 * ------------------------------------------------------------------------- */

export function Card({
  children,
  style,
  onPress,
  testID,
  padded = true,
}: {
  children: React.ReactNode;
  style?: StyleProp<ViewStyle>;
  onPress?: () => void;
  testID?: string;
  padded?: boolean;
}) {
  const s = useStyles(cardStyles);
  if (onPress) {
    return (
      <Pressable
        testID={testID}
        onPress={onPress}
        style={({ pressed }) => [s.card, padded && s.padded, pressed && s.pressed, style]}
        accessibilityRole="button"
      >
        {children}
      </Pressable>
    );
  }
  return (
    <View testID={testID} style={[s.card, padded && s.padded, style]}>
      {children}
    </View>
  );
}

const cardStyles = (t: AppTheme) => ({
  card: {
    backgroundColor: t.colors.surface,
    borderRadius: t.radius.lg,
    borderWidth: 1,
    borderColor: t.colors.border,
    marginBottom: t.spacing.md,
    ...t.shadow,
  } as ViewStyle,
  padded: { padding: t.spacing.lg } as ViewStyle,
  pressed: { opacity: 0.92, transform: [{ scale: 0.995 }] } as ViewStyle,
});

export function SectionHeader({ title, action, onAction }: { title: string; action?: string; onAction?: () => void }) {
  return (
    <Row style={{ justifyContent: 'space-between', marginTop: 8, marginBottom: 10 }}>
      <AppText variant="heading">{title}</AppText>
      {action && onAction ? (
        <Pressable onPress={onAction} hitSlop={8}>
          <AppText variant="caption" tone="brand">
            {action}
          </AppText>
        </Pressable>
      ) : null}
    </Row>
  );
}

export function Divider({ style }: { style?: StyleProp<ViewStyle> }) {
  const t = useTheme();
  return <View style={[{ height: 1, backgroundColor: t.colors.border, marginVertical: t.spacing.md }, style]} />;
}

/* ----------------------------------------------------------------------------
 * Buttons
 * ------------------------------------------------------------------------- */

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'success';

export function Button({
  title,
  onPress,
  variant = 'primary',
  icon,
  loading,
  disabled,
  size = 'md',
  style,
  testID,
  full,
}: {
  title: string;
  onPress?: () => void;
  variant?: ButtonVariant;
  icon?: IconName;
  loading?: boolean;
  disabled?: boolean;
  size?: 'sm' | 'md' | 'lg';
  style?: StyleProp<ViewStyle>;
  testID?: string;
  full?: boolean;
} & Pick<PressableProps, 'accessibilityLabel'>) {
  const t = useTheme();
  const palette: Record<ButtonVariant, { bg: string; fg: string; border: string }> = {
    primary: { bg: t.colors.primary, fg: t.colors.onPrimary, border: t.colors.primary },
    secondary: { bg: t.colors.surface, fg: t.colors.primary, border: t.colors.borderStrong },
    ghost: { bg: 'transparent', fg: t.colors.primary, border: 'transparent' },
    danger: { bg: t.colors.dangerLight, fg: t.colors.danger, border: t.colors.dangerLight },
    success: { bg: t.colors.success, fg: t.scheme === 'dark' ? '#04130E' : '#FFFFFF', border: t.colors.success },
  };
  const p = palette[variant];
  const pad = { sm: [8, 12], md: [12, 16], lg: [15, 20] }[size];
  const isDisabled = disabled || loading;
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      disabled={isDisabled}
      accessibilityRole="button"
      accessibilityState={{ disabled: !!isDisabled, busy: !!loading }}
      style={({ pressed }) => [
        {
          backgroundColor: p.bg,
          borderColor: p.border,
          borderWidth: 1,
          borderRadius: t.radius.md,
          paddingVertical: pad[0],
          paddingHorizontal: pad[1],
          flexDirection: 'row',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 8,
          opacity: isDisabled ? 0.55 : pressed ? 0.85 : 1,
          alignSelf: full ? 'stretch' : 'auto',
        },
        style,
      ]}
    >
      {loading ? <ActivityIndicator size="small" color={p.fg} /> : icon ? <Ionicons name={icon} size={size === 'sm' ? 15 : 18} color={p.fg} /> : null}
      <Text style={{ color: p.fg, fontWeight: '700', fontSize: size === 'sm' ? 13 : 15 }}>{title}</Text>
    </Pressable>
  );
}

export function IconButton({ icon, onPress, label, tone, badge }: { icon: IconName; onPress: () => void; label: string; tone?: string; badge?: number }) {
  const t = useTheme();
  return (
    <Pressable onPress={onPress} hitSlop={10} accessibilityLabel={label} accessibilityRole="button" style={{ padding: 6 }}>
      <Ionicons name={icon} size={22} color={tone || t.colors.textPrimary} />
      {badge ? (
        <View
          style={{
            position: 'absolute',
            top: 2,
            right: 0,
            minWidth: 16,
            height: 16,
            borderRadius: 8,
            backgroundColor: t.colors.danger,
            alignItems: 'center',
            justifyContent: 'center',
            paddingHorizontal: 3,
          }}
        >
          <Text style={{ color: '#fff', fontSize: 10, fontWeight: '800' }}>{badge > 99 ? '99+' : badge}</Text>
        </View>
      ) : null}
    </Pressable>
  );
}

/* ----------------------------------------------------------------------------
 * Inputs
 * ------------------------------------------------------------------------- */

export function TextField({
  label,
  hint,
  error,
  icon,
  style,
  multiline,
  right,
  ...rest
}: TextInputProps & { label?: string; hint?: string; error?: string | null; icon?: IconName; right?: React.ReactNode }) {
  const t = useTheme();
  const [focused, setFocused] = React.useState(false);
  return (
    <View style={{ marginBottom: t.spacing.md }}>
      {label ? (
        <AppText variant="caption" tone="secondary" style={{ marginBottom: 6 }}>
          {label}
        </AppText>
      ) : null}
      <View
        style={{
          flexDirection: 'row',
          alignItems: multiline ? 'flex-start' : 'center',
          backgroundColor: t.colors.surface,
          borderWidth: 1.5,
          borderColor: error ? t.colors.danger : focused ? t.colors.primary : t.colors.border,
          borderRadius: t.radius.md,
          paddingHorizontal: 12,
        }}
      >
        {icon ? <Ionicons name={icon} size={18} color={t.colors.textMuted} style={{ marginRight: 8, marginTop: multiline ? 12 : 0 }} /> : null}
        <TextInput
          placeholderTextColor={t.colors.textMuted}
          onFocus={(e) => {
            setFocused(true);
            rest.onFocus?.(e);
          }}
          onBlur={(e) => {
            setFocused(false);
            rest.onBlur?.(e);
          }}
          multiline={multiline}
          style={[
            {
              flex: 1,
              color: t.colors.textPrimary,
              fontSize: 15,
              paddingVertical: 12,
              minHeight: multiline ? 96 : undefined,
              textAlignVertical: multiline ? 'top' : 'center',
              ...(Platform.OS === 'web' ? ({ outlineStyle: 'none' } as object) : {}),
            },
            style,
          ]}
          {...rest}
        />
        {right}
      </View>
      {error ? (
        <AppText variant="caption" tone="danger" style={{ marginTop: 4 }}>
          {error}
        </AppText>
      ) : hint ? (
        <AppText variant="caption" tone="muted" style={{ marginTop: 4 }}>
          {hint}
        </AppText>
      ) : null}
    </View>
  );
}

export function Chip({
  label,
  selected,
  onPress,
  icon,
  testID,
  count,
}: {
  label: string;
  selected?: boolean;
  onPress?: () => void;
  icon?: IconName;
  testID?: string;
  count?: number;
}) {
  const t = useTheme();
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityState={{ selected: !!selected }}
      style={({ pressed }) => ({
        flexDirection: 'row',
        alignItems: 'center',
        gap: 6,
        paddingHorizontal: 13,
        paddingVertical: 8,
        borderRadius: t.radius.full,
        borderWidth: 1,
        borderColor: selected ? t.colors.primary : t.colors.border,
        backgroundColor: selected ? t.colors.primary : t.colors.surface,
        marginRight: 8,
        marginBottom: 8,
        opacity: pressed ? 0.85 : 1,
      })}
    >
      {icon ? <Ionicons name={icon} size={14} color={selected ? t.colors.onPrimary : t.colors.textSecondary} /> : null}
      <Text style={{ fontSize: 13, fontWeight: '600', color: selected ? t.colors.onPrimary : t.colors.textSecondary }}>{label}</Text>
      {typeof count === 'number' ? (
        <Text style={{ fontSize: 11, fontWeight: '700', color: selected ? t.colors.onPrimary : t.colors.textMuted }}>{count}</Text>
      ) : null}
    </Pressable>
  );
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: Array<{ value: T; label: string; badge?: number }>;
  value: T;
  onChange: (v: T) => void;
}) {
  const t = useTheme();
  return (
    <View
      style={{
        flexDirection: 'row',
        backgroundColor: t.colors.surfaceMuted,
        borderRadius: t.radius.md,
        padding: 4,
        marginBottom: t.spacing.md,
      }}
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <Pressable
            key={o.value}
            onPress={() => onChange(o.value)}
            accessibilityRole="tab"
            accessibilityState={{ selected: active }}
            style={{
              flex: 1,
              paddingVertical: 9,
              borderRadius: t.radius.sm + 2,
              backgroundColor: active ? t.colors.surface : 'transparent',
              alignItems: 'center',
              flexDirection: 'row',
              justifyContent: 'center',
              gap: 6,
              ...(active ? t.shadow : {}),
            }}
          >
            <Text style={{ fontWeight: '700', fontSize: 13, color: active ? t.colors.textPrimary : t.colors.textMuted }}>{o.label}</Text>
            {o.badge ? (
              <View style={{ backgroundColor: t.colors.primary, borderRadius: 9, paddingHorizontal: 6, minWidth: 18, alignItems: 'center' }}>
                <Text style={{ color: t.colors.onPrimary, fontSize: 11, fontWeight: '800' }}>{o.badge}</Text>
              </View>
            ) : null}
          </Pressable>
        );
      })}
    </View>
  );
}

/* ----------------------------------------------------------------------------
 * Status & identity
 * ------------------------------------------------------------------------- */

type Tone = 'neutral' | 'brand' | 'success' | 'warning' | 'danger';

const STATUS_TONES: Record<string, Tone> = {
  OPEN: 'brand',
  DRAFT: 'neutral',
  RESERVED: 'warning',
  BOOKED: 'brand',
  AWAITING_COMMITMENTS: 'warning',
  CONFIRMED: 'brand',
  IN_PROGRESS: 'brand',
  COMPLETION_SUBMITTED: 'warning',
  DISPUTED: 'danger',
  SETTLED: 'success',
  COMPLETED: 'success',
  VERIFIED: 'success',
  PENDING: 'warning',
  REFUNDED: 'neutral',
  CANCELLED: 'neutral',
  EXPIRED: 'neutral',
  REJECTED: 'danger',
  UNVERIFIED: 'warning',
};

export function Badge({ label, tone = 'neutral', icon }: { label: string; tone?: Tone; icon?: IconName }) {
  const t = useTheme();
  const map: Record<Tone, [string, string]> = {
    neutral: [t.colors.surfaceMuted, t.colors.textSecondary],
    brand: [t.colors.primaryLight, t.colors.primary],
    success: [t.colors.successLight, t.colors.success],
    warning: [t.colors.warningLight, t.colors.warning],
    danger: [t.colors.dangerLight, t.colors.danger],
  };
  const [bg, fg] = map[tone];
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 4, backgroundColor: bg, borderRadius: t.radius.full, paddingHorizontal: 9, paddingVertical: 4, alignSelf: 'flex-start' }}>
      {icon ? <Ionicons name={icon} size={12} color={fg} /> : null}
      <Text style={{ color: fg, fontSize: 11.5, fontWeight: '700' }}>{label}</Text>
    </View>
  );
}

export function StatusPill({ status }: { status: string }) {
  return <Badge label={labelFor(status)} tone={STATUS_TONES[status] || 'neutral'} />;
}

export function Avatar({ uri, name, size = 40, verified }: { uri?: string | null; name?: string | null; size?: number; verified?: boolean }) {
  const t = useTheme();
  return (
    <View style={{ width: size, height: size }}>
      {uri ? (
        <Image source={{ uri }} style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: t.colors.surfaceMuted }} />
      ) : (
        <View
          style={{
            width: size,
            height: size,
            borderRadius: size / 2,
            backgroundColor: t.colors.primaryLight,
            alignItems: 'center',
            justifyContent: 'center',
          }}
        >
          <Text style={{ color: t.colors.primary, fontWeight: '800', fontSize: size * 0.38 }}>{initials(name)}</Text>
        </View>
      )}
      {verified ? (
        <View style={{ position: 'absolute', right: -2, bottom: -2, backgroundColor: t.colors.surface, borderRadius: 10, padding: 1 }}>
          <Ionicons name="checkmark-circle" size={Math.max(14, size * 0.32)} color={t.colors.success} />
        </View>
      ) : null}
    </View>
  );
}

export function Stat({ label, value, icon }: { label: string; value: string; icon?: IconName }) {
  const t = useTheme();
  return (
    <View style={{ flex: 1, alignItems: 'center', paddingVertical: 4 }}>
      <Row gap={4}>
        {icon ? <Ionicons name={icon} size={14} color={t.colors.primary} /> : null}
        <AppText variant="heading">{value}</AppText>
      </Row>
      <AppText variant="micro" tone="muted" style={{ marginTop: 2, textTransform: 'uppercase' }}>
        {label}
      </AppText>
    </View>
  );
}

export function InfoRow({ icon, label, value }: { icon: IconName; label: string; value: React.ReactNode }) {
  const t = useTheme();
  return (
    <Row style={{ paddingVertical: 8 }} gap={10}>
      <Ionicons name={icon} size={17} color={t.colors.textMuted} />
      <AppText variant="caption" tone="secondary" style={{ flex: 1 }}>
        {label}
      </AppText>
      {typeof value === 'string' || typeof value === 'number' ? (
        <AppText variant="bodyStrong" style={{ fontSize: 14, textAlign: 'right', flexShrink: 1 }}>
          {value}
        </AppText>
      ) : (
        value
      )}
    </Row>
  );
}

export function ListItem({
  icon,
  title,
  subtitle,
  onPress,
  right,
  tone,
}: {
  icon: IconName;
  title: string;
  subtitle?: string;
  onPress?: () => void;
  right?: React.ReactNode;
  tone?: 'danger';
}) {
  const t = useTheme();
  const color = tone === 'danger' ? t.colors.danger : t.colors.textPrimary;
  return (
    <Pressable
      onPress={onPress}
      disabled={!onPress}
      style={({ pressed }) => ({ flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 13, opacity: pressed ? 0.7 : 1 })}
    >
      <View style={{ width: 34, height: 34, borderRadius: 10, backgroundColor: tone === 'danger' ? t.colors.dangerLight : t.colors.primaryLight, alignItems: 'center', justifyContent: 'center' }}>
        <Ionicons name={icon} size={18} color={tone === 'danger' ? t.colors.danger : t.colors.primary} />
      </View>
      <View style={{ flex: 1 }}>
        <Text style={{ color, fontWeight: '600', fontSize: 15 }}>{title}</Text>
        {subtitle ? <AppText variant="caption" tone="muted">{subtitle}</AppText> : null}
      </View>
      {right ?? (onPress ? <Ionicons name="chevron-forward" size={18} color={t.colors.textMuted} /> : null)}
    </Pressable>
  );
}

/* ----------------------------------------------------------------------------
 * Feedback states
 * ------------------------------------------------------------------------- */

export function Banner({ tone = 'brand', icon, title, message, action, onAction }: {
  tone?: Tone;
  icon?: IconName;
  title?: string;
  message: string;
  action?: string;
  onAction?: () => void;
}) {
  const t = useTheme();
  const map: Record<Tone, [string, string]> = {
    neutral: [t.colors.surfaceMuted, t.colors.textSecondary],
    brand: [t.colors.primaryLight, t.colors.primary],
    success: [t.colors.successLight, t.colors.success],
    warning: [t.colors.warningLight, t.colors.warning],
    danger: [t.colors.dangerLight, t.colors.danger],
  };
  const [bg, fg] = map[tone];
  return (
    <View style={{ backgroundColor: bg, borderRadius: t.radius.md, padding: 12, marginBottom: t.spacing.md, flexDirection: 'row', gap: 10, alignItems: 'flex-start' }}>
      {icon ? <Ionicons name={icon} size={18} color={fg} style={{ marginTop: 1 }} /> : null}
      <View style={{ flex: 1 }}>
        {title ? <Text style={{ color: fg, fontWeight: '800', fontSize: 14, marginBottom: 2 }}>{title}</Text> : null}
        <Text style={{ color: t.colors.textPrimary, fontSize: 13, lineHeight: 18 }}>{message}</Text>
        {action && onAction ? (
          <Pressable onPress={onAction} style={{ marginTop: 6 }}>
            <Text style={{ color: fg, fontWeight: '800', fontSize: 13 }}>{action} →</Text>
          </Pressable>
        ) : null}
      </View>
    </View>
  );
}

export function EmptyState({ icon = 'sparkles-outline', title, message, action, onAction }: {
  icon?: IconName;
  title: string;
  message?: string;
  action?: string;
  onAction?: () => void;
}) {
  const t = useTheme();
  return (
    <View style={{ alignItems: 'center', paddingVertical: 48, paddingHorizontal: 24 }}>
      <View style={{ width: 64, height: 64, borderRadius: 32, backgroundColor: t.colors.primaryLight, alignItems: 'center', justifyContent: 'center', marginBottom: 14 }}>
        <Ionicons name={icon} size={30} color={t.colors.primary} />
      </View>
      <AppText variant="heading" style={{ textAlign: 'center' }}>
        {title}
      </AppText>
      {message ? (
        <AppText variant="caption" tone="muted" style={{ textAlign: 'center', marginTop: 6, lineHeight: 19 }}>
          {message}
        </AppText>
      ) : null}
      {action && onAction ? <Button title={action} onPress={onAction} style={{ marginTop: 16 }} /> : null}
    </View>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const msg = error instanceof Error ? error.message : 'Something went wrong';
  const offline = /network|fetch|abort|timeout/i.test(msg);
  return (
    <EmptyState
      icon={offline ? 'cloud-offline-outline' : 'alert-circle-outline'}
      title={offline ? 'You appear to be offline' : 'Something went wrong'}
      message={offline ? 'Check your connection and try again.' : msg}
      action={onRetry ? 'Try again' : undefined}
      onAction={onRetry}
    />
  );
}

export function LoadingState({ label }: { label?: string }) {
  const t = useTheme();
  return (
    <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', padding: 40 }}>
      <ActivityIndicator size="large" color={t.colors.primary} />
      {label ? (
        <AppText variant="caption" tone="muted" style={{ marginTop: 10 }}>
          {label}
        </AppText>
      ) : null}
    </View>
  );
}

export function Skeleton({ height = 16, width = '100%', radius = 8, style }: { height?: number; width?: number | `${number}%`; radius?: number; style?: StyleProp<ViewStyle> }) {
  const t = useTheme();
  const opacity = useRef(new Animated.Value(0.55)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(opacity, { toValue: 1, duration: 650, useNativeDriver: true }),
        Animated.timing(opacity, { toValue: 0.55, duration: 650, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [opacity]);
  return <Animated.View style={[{ height, width, borderRadius: radius, backgroundColor: t.colors.skeleton, opacity }, style]} />;
}

export function CardSkeleton({ count = 3 }: { count?: number }) {
  return (
    <>
      {Array.from({ length: count }).map((_, i) => (
        <Card key={i}>
          <Row style={{ justifyContent: 'space-between' }}>
            <Skeleton width={90} height={20} radius={10} />
            <Skeleton width={70} height={22} />
          </Row>
          <Skeleton height={18} width="80%" style={{ marginTop: 14 }} />
          <Skeleton height={13} width="95%" style={{ marginTop: 10 }} />
          <Skeleton height={13} width="60%" style={{ marginTop: 6 }} />
        </Card>
      ))}
    </>
  );
}

/** Transient inline feedback that fades after a few seconds. */
export function useFlash(): [React.ReactNode, (msg: string, tone?: Tone) => void] {
  const [state, setState] = React.useState<{ msg: string; tone: Tone } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const show = React.useCallback((msg: string, tone: Tone = 'success') => {
    setState({ msg, tone });
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState(null), tone === 'danger' ? 6000 : 3500);
  }, []);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  const node = state ? (
    <Banner tone={state.tone} icon={state.tone === 'danger' ? 'alert-circle' : 'checkmark-circle'} message={state.msg} />
  ) : null;
  return [node, show];
}
