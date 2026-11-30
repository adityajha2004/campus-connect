import { Redirect } from "expo-router";
import { useAuth } from "../src/providers/AppProviders";
export default function Index() {
  const { token, loading } = useAuth();
  if (loading) return null;
  return <Redirect href={token ? "/(tabs)/explore" : "/(auth)/login"} />;
}
