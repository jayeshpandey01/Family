import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.personalaiworld.app",
  appName: "PersonalAIWorld",
  webDir: "dist",
  server: {
    androidScheme: "https",
  },
};

export default config;
