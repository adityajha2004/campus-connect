import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { StyleSheet, useColorScheme } from 'react-native';
import { THEME_PALETTES, THEME_TOKENS, type ColorSchemeName, type ThemeColors } from '@campus-connect/config';
import { getThemePreference, setThemePreference, type ThemePreference } from '../services/storage';

export interface AppTheme {
  scheme: ColorSchemeName;
  colors: ThemeColors;
  radius: typeof THEME_TOKENS.radius;
  spacing: typeof THEME_TOKENS.spacing;
  type: typeof THEME_TOKENS.typography;
  shadow: {
    shadowColor: string;
    shadowOpacity: number;
    shadowRadius: number;
    shadowOffset: { width: number; height: number };
    elevation: number;
  };
}

interface ThemeContextValue {
  theme: AppTheme;
  preference: ThemePreference;
  setPreference: (pref: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

function buildTheme(scheme: ColorSchemeName): AppTheme {
  return {
    scheme,
    colors: THEME_PALETTES[scheme],
    radius: THEME_TOKENS.radius,
    spacing: THEME_TOKENS.spacing,
    type: THEME_TOKENS.typography,
    shadow:
      scheme === 'dark'
        ? { shadowColor: '#000', shadowOpacity: 0.35, shadowRadius: 12, shadowOffset: { width: 0, height: 6 }, elevation: 3 }
        : { shadowColor: '#1E1B4B', shadowOpacity: 0.07, shadowRadius: 14, shadowOffset: { width: 0, height: 6 }, elevation: 2 },
  };
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const system = useColorScheme();
  const [preference, setPref] = useState<ThemePreference>('system');

  useEffect(() => {
    getThemePreference().then(setPref).catch(() => {});
  }, []);

  const setPreference = useCallback((pref: ThemePreference) => {
    setPref(pref);
    setThemePreference(pref).catch(() => {});
  }, []);

  const scheme: ColorSchemeName = preference === 'system' ? (system === 'dark' ? 'dark' : 'light') : preference;
  const theme = useMemo(() => buildTheme(scheme), [scheme]);
  const value = useMemo(() => ({ theme, preference, setPreference }), [theme, preference, setPreference]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useThemeContext(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used inside ThemeProvider');
  return ctx;
}

export function useTheme(): AppTheme {
  return useThemeContext().theme;
}

/** Memoised themed StyleSheet: `const styles = useStyles(makeStyles)`. */
export function useStyles<T extends StyleSheet.NamedStyles<T>>(factory: (t: AppTheme) => T): T {
  const theme = useTheme();
  return useMemo(() => StyleSheet.create(factory(theme)), [theme, factory]);
}
