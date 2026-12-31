/**
 * What onnxruntime-web expects and an AudioWorklet does not have. Imported
 * before it, because it reads some of these while loading.
 */
const scope = globalThis as unknown as Record<string, unknown>;

scope.performance ??= { timeOrigin: 0, now: () => Date.now() };

scope.URL ??= class {
  href: string;
  constructor(path: string) {
    this.href = String(path);
  }
};

scope.TextDecoder ??= class {
  decode(input?: ArrayBufferView | ArrayBuffer) {
    if (!input) return "";
    const bytes = ArrayBuffer.isView(input)
      ? new Uint8Array(input.buffer, input.byteOffset, input.byteLength)
      : new Uint8Array(input);
    let escaped = "";
    for (const byte of bytes) escaped += "%" + byte.toString(16).padStart(2, "0");
    return decodeURIComponent(escaped);
  }
};

scope.TextEncoder ??= class {
  encode(text: string) {
    const bytes = encodeURIComponent(text).match(/%[0-9A-F]{2}|./g) ?? [];
    return Uint8Array.from(bytes, (part) =>
      part.length === 3 ? parseInt(part.slice(1), 16) : part.charCodeAt(0)
    );
  }
};
