const rawApiBase = import.meta.env.VITE_API_BASE_URL as string | undefined;

export const env = {
  apiBaseUrl: (rawApiBase && rawApiBase.trim().length > 0 ? rawApiBase : "/api/v1").replace(
    /\/+$/,
    "",
  ),
} as const;
