const REDACTED = "[REDACTED]";

const PATTERNS: Array<{ regex: RegExp; replace: string }> = [
  { regex: /(authorization\s*[:=]\s*bearer\s+)\S+/gi, replace: `$1${REDACTED}` },
  { regex: /(\bbearer\s+)[A-Za-z0-9._\-+=/]+/gi, replace: `$1${REDACTED}` },
  {
    regex: /([?&](?:key|api[_-]?key|access_token|token|password|secret|auth)=)[^&\s"']+/gi,
    replace: `$1${REDACTED}`,
  },
  {
    regex: /((?:api[_-]?key|x-goog-api-key|x-api-key|client_secret)\s*[:=]\s*)\S+/gi,
    replace: `$1${REDACTED}`,
  },
  { regex: /\bAIza[0-9A-Za-z\-_]{20,}\b/g, replace: REDACTED },
  { regex: /\bgsk_[0-9A-Za-z]{20,}\b/g, replace: REDACTED },
  { regex: /\bsk-or-v1-[0-9A-Za-z\-_]+\b/g, replace: REDACTED },
  { regex: /\bsk-[0-9A-Za-z]{20,}\b/g, replace: REDACTED },
];

export function redactText(value: string): string {
  let redacted = value;
  for (const { regex, replace } of PATTERNS) {
    redacted = redacted.replace(regex, replace);
  }
  return redacted;
}

function redactArg(value: unknown): unknown {
  if (typeof value === "string") {
    return redactText(value);
  }
  if (value instanceof Error) {
    const copy = new Error(redactText(value.message));
    copy.name = value.name;
    copy.stack = value.stack ? redactText(value.stack) : value.stack;
    return copy;
  }
  return value;
}

type ConsoleMethod = "log" | "info" | "warn" | "error" | "debug";

export function installConsoleRedaction(): void {
  const marker = console as Console & { __krikbuzzRedacted?: boolean };
  if (marker.__krikbuzzRedacted) {
    return;
  }
  const methods: ConsoleMethod[] = ["log", "info", "warn", "error", "debug"];
  for (const method of methods) {
    const original = console[method].bind(console);
    console[method] = (...args: unknown[]) => {
      original(...args.map(redactArg));
    };
  }
  marker.__krikbuzzRedacted = true;
}

installConsoleRedaction();
