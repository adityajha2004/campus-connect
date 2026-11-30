declare const process: {
  env: {
    EXPO_PUBLIC_API_URL?: string;
    EXPO_PUBLIC_SUPABASE_URL?: string;
    EXPO_PUBLIC_SUPABASE_ANON_KEY?: string;
    EXPO_PUBLIC_APP_ENV?: string;
    EXPO_PUBLIC_DEMO_MODE?: string;
    [key: string]: string | undefined;
  };
};
