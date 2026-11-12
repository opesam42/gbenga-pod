import {
	env,
	createExecutionContext,
	waitOnExecutionContext,
} from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import worker from "../src";

const SECRET = "test-playback-secret-0123456789abcdef";
const TRACK_ID = "3112f8e3-af02-42f8-b52a-8126c07fad9d";
const OTHER_TRACK_ID = "f3132aa2-1bc5-44e7-97af-5a6ca088827e";
const ALLOWED_ORIGIN = "http://127.0.0.1:8000";

function encodeBase64Url(value) {
	const bytes = typeof value === "string"
		? new TextEncoder().encode(value)
		: value;
	let binary = "";

	for (const byte of bytes) {
		binary += String.fromCharCode(byte);
	}

	return btoa(binary)
		.replace(/\+/g, "-")
		.replace(/\//g, "_")
		.replace(/=+$/g, "");
}

async function createToken({
	trackId = TRACK_ID,
	exp = Math.floor(Date.now() / 1000) + 3600,
	secret = SECRET,
	payload = {},
} = {}) {
	const encodedHeader = encodeBase64Url(
		JSON.stringify({ alg: "HS256", typ: "JWT" }),
	);
	const encodedPayload = encodeBase64Url(
		JSON.stringify({ track_id: trackId, exp, ...payload }),
	);
	const signingInput = `${encodedHeader}.${encodedPayload}`;
	const key = await crypto.subtle.importKey(
		"raw",
		new TextEncoder().encode(secret),
		{ name: "HMAC", hash: "SHA-256" },
		false,
		["sign"],
	);
	const signature = await crypto.subtle.sign(
		"HMAC",
		key,
		new TextEncoder().encode(signingInput),
	);

	return `${signingInput}.${encodeBase64Url(new Uint8Array(signature))}`;
}

async function request(path, {
	method = "GET",
	token,
	origin = ALLOWED_ORIGIN,
} = {}) {
	const url = new URL(path, "https://worker.example.test");

	if (token) {
		url.searchParams.set("token", token);
	}

	const headers = origin ? { Origin: origin } : {};
	const context = createExecutionContext();
	const response = await worker.fetch(
		new Request(url, { method, headers }),
		{ ...env, PLAYBACK_TOKEN_SECRET: SECRET },
		context,
	);
	await waitOnExecutionContext(context);
	return response;
}

async function putFixture(key, value) {
	await env.MEDIA_BUCKET.put(key, value);
}

beforeEach(async () => {
	await putFixture(
		`hls/${TRACK_ID}/master.m3u8`,
		"#EXTM3U\n#EXTINF:10,\nsegment_00000.ts\n#EXTINF:10,\nsegment_00001.ts\n",
	);
	await putFixture(
		`hls/${TRACK_ID}/segment_00000.ts`,
		"segment-zero",
	);
	await putFixture(
		`hls/${TRACK_ID}/segment_00001.ts`,
		"segment-one",
	);
});

describe("HLS authorization", () => {
	it("rejects a request without a token", async () => {
		const response = await request(`/hls/${TRACK_ID}/master.m3u8`);

		expect(response.status).toBe(401);
		expect(await response.json()).toEqual({
			error: "Missing playback token",
		});
	});

	it("rejects an invalid token", async () => {
		const response = await request(
			`/hls/${TRACK_ID}/master.m3u8`,
			{ token: "not-a-jwt" },
		);

		expect(response.status).toBe(401);
		expect(await response.json()).toEqual({
			error: "Invalid or expired playback token",
		});
	});

	it("rejects an expired token", async () => {
		const token = await createToken({
			exp: Math.floor(Date.now() / 1000) - 1,
		});
		const response = await request(
			`/hls/${TRACK_ID}/master.m3u8`,
			{ token },
		);

		expect(response.status).toBe(401);
	});

	it("rejects a token signed with the wrong secret", async () => {
		const token = await createToken({ secret: "wrong-secret-0123456789abcdef" });
		const response = await request(
			`/hls/${TRACK_ID}/master.m3u8`,
			{ token },
		);

		expect(response.status).toBe(401);
	});

	it("rejects a token for another track", async () => {
		const token = await createToken({ trackId: OTHER_TRACK_ID });
		const response = await request(
			`/hls/${TRACK_ID}/master.m3u8`,
			{ token },
		);

		expect(response.status).toBe(403);
		expect(await response.json()).toEqual({
			error: "Token does not match this track",
		});
	});
});

describe("HLS media responses", () => {
	it("serves a segment with the expected media headers", async () => {
		const token = await createToken();
		const response = await request(
			`/hls/${TRACK_ID}/segment_00000.ts`,
			{ token },
		);

		expect(response.status).toBe(200);
		expect(response.headers.get("Content-Type")).toBe("video/mp2t");
		expect(response.headers.get("Cache-Control")).toBe("private, no-store");
		expect(response.headers.get("Access-Control-Allow-Origin"))
			.toBe(ALLOWED_ORIGIN);
		expect(
			new TextDecoder().decode(await response.arrayBuffer()),
		).toBe("segment-zero");
	});

	it("rewrites every manifest segment with the same token", async () => {
		const token = await createToken();
		const response = await request(
			`/hls/${TRACK_ID}/master.m3u8`,
			{ token },
		);
		const body = new TextDecoder().decode(await response.arrayBuffer());
		const encodedToken = encodeURIComponent(token);

		expect(response.status).toBe(200);
		expect(response.headers.get("Content-Type"))
			.toBe("application/vnd.apple.mpegurl");
		expect(body).toContain("#EXTM3U");
		expect(body).toContain(
			`https://worker.example.test/hls/${TRACK_ID}/segment_00000.ts?token=${encodedToken}`,
		);
		expect(body).toContain(
			`https://worker.example.test/hls/${TRACK_ID}/segment_00001.ts?token=${encodedToken}`,
		);
		expect(body).not.toContain("\nsegment_00000.ts\n");
	});

	it("returns 404 for a missing object", async () => {
		const token = await createToken();
		const response = await request(
			`/hls/${TRACK_ID}/segment_00002.ts`,
			{ token },
		);

		expect(response.status).toBe(404);
		expect(await response.json()).toEqual({
			error: "Media file not found",
		});
	});

	it("returns 404 for an invalid media filename", async () => {
		const token = await createToken();
		const response = await request(
			`/hls/${TRACK_ID}/private.txt`,
			{ token },
		);

		expect(response.status).toBe(404);
		expect(await response.json()).toEqual({
			error: "Invalid media file",
		});
	});

	it("supports HEAD without returning a body", async () => {
		const token = await createToken();
		const response = await request(
			`/hls/${TRACK_ID}/segment_00000.ts`,
			{ method: "HEAD", token },
		);

		expect(response.status).toBe(200);
		expect(response.headers.get("Content-Type")).toBe("video/mp2t");
		expect(await response.text()).toBe("");
	});
});

describe("Worker protocol", () => {
	it("handles CORS preflight for an allowed origin", async () => {
		const response = await request("/hls/invalid", {
			method: "OPTIONS",
		});

		expect(response.status).toBe(204);
		expect(response.headers.get("Access-Control-Allow-Origin"))
			.toBe(ALLOWED_ORIGIN);
		expect(response.headers.get("Access-Control-Allow-Methods"))
			.toBe("GET, HEAD, OPTIONS");
	});

	it("does not grant CORS access to an unapproved origin", async () => {
		const token = await createToken();
		const response = await request(
			`/hls/${TRACK_ID}/segment_00000.ts`,
			{ token, origin: "https://unapproved.example.test" },
		);

		expect(response.status).toBe(200);
		expect(response.headers.get("Access-Control-Allow-Origin")).toBeNull();
	});

	it("rejects unsupported methods", async () => {
		const response = await request(
			`/hls/${TRACK_ID}/master.m3u8`,
			{ method: "POST" },
		);

		expect(response.status).toBe(405);
		expect(await response.json()).toEqual({
			error: "Method not allowed",
		});
	});
});
