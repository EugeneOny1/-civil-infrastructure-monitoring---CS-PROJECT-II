import { Container, getContainer } from "@cloudflare/containers";

export interface Env {
  INFRAVISION_CONTAINER: DurableObjectNamespace<InfraVisionContainer>;

  // Non-sensitive runtime configuration (wrangler.jsonc vars)
  FLASK_ENV?: string;
  DB_NAME?: string;
  REQUIRE_PERSISTENT_DB?: string;
  ENABLE_DEMO_OTP?: string;
  STORAGE_BACKEND?: string;
  AZURE_STORAGE_CONTAINER?: string;
  MODEL_VERSION?: string;
  DETECTION_CONFIDENCE_THRESHOLD?: string;
  DUPLICATE_IOU_THRESHOLD?: string;
  CORS_ORIGINS?: string;
  SMTP_HOST?: string;
  SMTP_PORT?: string;
  SMTP_SENDER?: string;
  SMTP_USE_TLS?: string;
  GOOGLE_CLIENT_ID?: string;

  // Encrypted Worker secrets (configured via `wrangler secret put` or CI)
  MONGO_URI?: string;
  SECRET_KEY?: string;
  JWT_SECRET_KEY?: string;
  AZURE_STORAGE_CONNECTION_STRING?: string;
  SMTP_USER?: string;
  SMTP_PASSWORD?: string;
  GOOGLE_CLIENT_SECRET?: string;
  ACS_EMAIL_CONNECTION_STRING?: string;
  ACS_EMAIL_SENDER?: string;
  ENABLE_ACS_EMAIL?: string;
  BREVO_API_KEY?: string;
  BREVO_SENDER_EMAIL?: string;
}

const FORWARDED_ENV_KEYS: ReadonlyArray<keyof Env> = [
  "FLASK_ENV",
  "DB_NAME",
  "REQUIRE_PERSISTENT_DB",
  "ENABLE_DEMO_OTP",
  "STORAGE_BACKEND",
  "AZURE_STORAGE_CONTAINER",
  "MODEL_VERSION",
  "DETECTION_CONFIDENCE_THRESHOLD",
  "DUPLICATE_IOU_THRESHOLD",
  "CORS_ORIGINS",
  "MONGO_URI",
  "SECRET_KEY",
  "JWT_SECRET_KEY",
  "AZURE_STORAGE_CONNECTION_STRING",
  "SMTP_HOST",
  "SMTP_PORT",
  "SMTP_USER",
  "SMTP_PASSWORD",
  "SMTP_SENDER",
  "SMTP_USE_TLS",
  "GOOGLE_CLIENT_ID",
  "GOOGLE_CLIENT_SECRET",
  "ENABLE_ACS_EMAIL",
  "ACS_EMAIL_CONNECTION_STRING",
  "ACS_EMAIL_SENDER",
  "BREVO_API_KEY",
  "BREVO_SENDER_EMAIL",
];

function buildContainerEnv(env: Env): Record<string, string> {
  const vars: Record<string, string> = {
    PORT: "8080",
    FLASK_ENV: env.FLASK_ENV || "production",
    REQUIRE_PERSISTENT_DB: env.REQUIRE_PERSISTENT_DB || "True",
    ENABLE_DEMO_OTP: "False",
    STORAGE_BACKEND: env.STORAGE_BACKEND || "azure",
    AZURE_STORAGE_CONTAINER: env.AZURE_STORAGE_CONTAINER || "defect-images",
    MODEL_VERSION: env.MODEL_VERSION || "ssd_mobilenet_v2_lr00015_step1500_v2_1",
    DETECTION_CONFIDENCE_THRESHOLD: env.DETECTION_CONFIDENCE_THRESHOLD || "0.30",
    DUPLICATE_IOU_THRESHOLD: env.DUPLICATE_IOU_THRESHOLD || "0.50",
  };

  for (const key of FORWARDED_ENV_KEYS) {
    const value = env[key];
    if (typeof value === "string" && value.trim().length > 0) {
      vars[key] = value.trim();
    }
  }

  // Explicitly omit Azure Managed Identity variables so storage.py uses
  // AZURE_STORAGE_CONNECTION_STRING outside Azure Container Apps.
  delete vars.AZURE_STORAGE_ACCOUNT_URL;
  delete vars.AZURE_CLIENT_ID;

  return vars;
}

export class InfraVisionContainer extends Container<Env> {
  // Flask/Gunicorn listens on port 8080 inside Dockerfile
  defaultPort = 8080;

  // Keep the TensorFlow V2.1 container warm during demos; scale to zero when idle
  sleepAfter = "30m";

  // Required for outbound HTTPS/TLS to MongoDB Atlas, Azure Blob Storage, Open-Meteo, and SMTP
  enableInternet = true;

  constructor(ctx: ConstructorParameters<typeof Container<Env>>[0], env: Env) {
    super(ctx, env);
    this.envVars = buildContainerEnv(env);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    // Route all requests to a single named warm instance so every call reuses
    // the already-loaded V2.1 SSD-MobileNetV2 SavedModel and MongoDB pool.
    const container = getContainer(env.INFRAVISION_CONTAINER, "infravision-primary-v2");
    const upstreamResponse = await container.fetch(request);

    const headers = new Headers(upstreamResponse.headers);
    headers.set("X-InfraVision-Runtime", "cloudflare-containers");

    // Never cache authenticated, dynamic, or user-scoped API responses at the edge
    if (
      url.pathname.startsWith("/api/") ||
      url.pathname === "/ready" ||
      url.pathname === "/health"
    ) {
      headers.set("Cache-Control", "no-store, no-cache, must-revalidate, private");
      headers.set("Pragma", "no-cache");
      headers.set("Expires", "0");
    }

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers,
    });
  },
};
