const ALLOWED_ORIGINS = new Set([
  "http://127.0.0.1:8000",
  "http://localhost:8000",
  "http://localhost:3000",
  "http://20.87.214.0",
]);

export default {
  async fetch(request, env) {
    const origin = request.headers.get("Origin");
    const corsOrigin = ALLOWED_ORIGINS.has(origin) ? origin : null;

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: corsHeaders(corsOrigin),
      });
    }

    if (request.method !== "GET" && request.method !== "HEAD") {
      return jsonError("Method not allowed", 405, corsOrigin);
    }

    const url = new URL(request.url);

    // validate the HLS path
    const match = url.pathname.match(/^\/hls\/([0-9a-f-]{36})\/([^/]+)$/i);
    if (!match) {
      return jsonError("Invalid media path", 404, corsOrigin);
    }

    // extract track, filename and token
    const trackId = match[1];
    const filename = match[2];
    const token = url.searchParams.get("token");

    if (!token) {
      return jsonError("Missing playback token", 401, corsOrigin);
    }

    // verify the token
    let claims;

    try {
      claims = await verifyJwt(token, env.PLAYBACK_TOKEN_SECRET);
    } catch {
      return jsonError("Invalid or expired playback token", 401, corsOrigin);
    }

    if (claims.track_id !== trackId) {
      return jsonError("Token does not match this track", 403, corsOrigin);
    }

    if (!["master.m3u8"].includes(filename)
      && !/^segment_\d{5}\.ts$/i.test(filename)) {
      return jsonError("Invalid media file", 404, corsOrigin);
    }

    // build the private R2 object key and then fetch the object form R2
    const objectKey = `hls/${trackId}/${filename}`;
    const object = await env.MEDIA_BUCKET.get(objectKey);

    if (!object) {
      return jsonError("Media file not found", 404, corsOrigin);
    }

    const headers = new Headers();
    headers.set("Cache-Control", "private, no-store");
    headers.set("Content-Type", contentType(filename));

    if (corsOrigin) {
      applyCors(headers, corsOrigin);
    }

    // HANDLE HEAD RESPONSE - that gives the requester metadata
    if (request.method === "HEAD") {
      return new Response(null, {
        status: 200,
        headers,
      });
    }

    // rewrite manifest file
    if (filename === "master.m3u8") {
      const manifest = await object.text();
      const rewrittenManifest = rewriteManifest(
        manifest,
        url.origin,
        trackId,
        token,
      );

      return new Response(rewrittenManifest, {
        status: 200,
        headers,
      });
    }

    return new Response(object.body, {
      status: 200,
      headers,
    });
  },
};

function rewriteManifest(manifest, origin, trackId, token) {
  return manifest
    .split("\n")
    .map((line) => {
      const trimmed = line.trim();

      if (!trimmed || trimmed.startsWith("#")) {
        return line;
      }

      const encodedToken = encodeURIComponent(token);

      return `${origin}/hls/${trackId}/${trimmed}?token=${encodedToken}`;
    })
    .join("\n");
}

function contentType(filename) {
  if (filename.endsWith(".m3u8")) {
    return "application/vnd.apple.mpegurl";
  }

  return "video/mp2t";
}

function corsHeaders(origin) {
  const headers = new Headers();

  if (origin) {
    applyCors(headers, origin);
  }

  return headers;
}

function applyCors(headers, origin) {
  headers.set("Access-Control-Allow-Origin", origin);
  headers.set("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS");
  headers.set("Access-Control-Allow-Headers", "Range, Content-Type");
  headers.set("Access-Control-Expose-Headers", "Content-Length, Content-Range, ETag");
  headers.set("Vary", "Origin");
}

function jsonError(message, status, origin) {
  const headers = new Headers({
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
  });

  if (origin) {
    applyCors(headers, origin);
  }

  return new Response(JSON.stringify({ error: message }), {
    status,
    headers,
  });
}

async function verifyJwt(token, secret) {
  const parts = token.split(".");

  if (parts.length !== 3) {
    throw new Error("Invalid JWT format");
  }

  const [encodedHeader, encodedPayload, encodedSignature] = parts;
  const header = JSON.parse(decodeBase64Url(encodedHeader));
  const payload = JSON.parse(decodeBase64Url(encodedPayload));

  if (header.alg !== "HS256" || header.typ !== "JWT") {
    throw new Error("Unsupported JWT");
  }

  if (!payload.track_id || typeof payload.exp !== "number") {
    throw new Error("Invalid JWT claims");
  }

  if (payload.exp <= Math.floor(Date.now() / 1000)) {
    throw new Error("JWT expired");
  }

  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["verify"],
  );

  const valid = await crypto.subtle.verify(
    "HMAC",
    key,
    decodeBase64UrlBytes(encodedSignature),
    new TextEncoder().encode(`${encodedHeader}.${encodedPayload}`),
  );

  if (!valid) {
    throw new Error("Invalid JWT signature");
  }

  return payload;
}

function decodeBase64Url(value) {
  return new TextDecoder().decode(decodeBase64UrlBytes(value));
}

function decodeBase64UrlBytes(value) {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/")
    + "=".repeat((4 - (value.length % 4)) % 4);

  const binary = atob(padded);
  return Uint8Array.from(binary, (character) => character.charCodeAt(0));
}