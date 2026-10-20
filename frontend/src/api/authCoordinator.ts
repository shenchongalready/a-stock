import { runWithAuthCookieLock } from "./authCookieLock";
export type AuthRequestCategory = "credential" | "cookie-write" | "session" | "protected" | "public";
export type AuthOperationKind = "cookie-intent" | "reconcile" | "unauthorized";
export type AuthReconcileKey = "focus" | `epoch:${string}`;

export interface UnauthorizedEventDetail {
  generation: number;
  category: "session" | "protected";
}

export interface AuthOperationToken {
  readonly id: number;
  readonly generation: number;
  readonly kind: AuthOperationKind;
  readonly maskIdentity: boolean;
  readonly reconcileKey?: AuthReconcileKey;
}

export interface AuthReconcileRequest {
  clearImmediately: boolean;
  fetch: boolean;
}

type AuthReconcileRunner = (owner: AuthOperationToken, request: AuthReconcileRequest) => Promise<void>;
type CookieWriteRunner = <T>(intentId: string, execute: () => Promise<T>) => Promise<T>;

const PUBLIC_AUTH_PATHS = new Set([
  "/auth/status", "/auth/register", "/auth/bootstrap-admin", "/auth/password-reset/consume",
]);

let authGeneration = 0;
let operationSequence = 0;
let currentOwner: AuthOperationToken | null = null;
let authRuntimeVersion = 0;
const runtimeListeners = new Set<() => void>();

let secretSequence = 0;
const loginSecrets = new Map<string, string>();
let intentSequence = 0;
let latestIntentId = 0;
let cookieStateDirty = false;
let settledIntentId = 0;
const inFlightIntents = new Map<string, Promise<AuthIntentResult<unknown>>>();
let cookieWriteRunner: CookieWriteRunner = runWithAuthCookieLock;

let epochSequence = 0;
const epochPublishers = new Set<(epoch: string) => void>();
let reconcileRunner: AuthReconcileRunner | null = null;
let activeReconcile: { owner: AuthOperationToken; promise: Promise<void> } | null = null;
let pendingReconcile: {
  key: AuthReconcileKey; clearImmediately: boolean; promise: Promise<void>; resolve: () => void;
} | null = null;

function notifyRuntime() {
  authRuntimeVersion += 1;
  runtimeListeners.forEach((listener) => listener());
}

export function getAuthGeneration(): number { return authGeneration; }
export function isCurrentAuthGeneration(generation: number): boolean { return generation === authGeneration; }
export function isCurrentAuthOperation(owner: AuthOperationToken): boolean { return currentOwner?.id === owner.id; }
export function areAuthWritesFrozen(): boolean { return currentOwner !== null; }
export function shouldMaskAuthIdentity(): boolean { return currentOwner?.maskIdentity ?? false; }
export function getAuthRuntimeSnapshot(): number { return authRuntimeVersion; }
export function subscribeAuthRuntime(listener: () => void): () => void {
  runtimeListeners.add(listener);
  return () => runtimeListeners.delete(listener);
}

/** 兼容旧请求代次测试；业务操作应使用 beginAuthOperation。 */
export function advanceAuthGeneration(): number {
  authGeneration += 1;
  notifyRuntime();
  return authGeneration;
}

export function beginAuthOperation(kind: AuthOperationKind, maskIdentity = true, reconcileKey?: AuthReconcileKey): AuthOperationToken {
  operationSequence += 1;
  authGeneration += 1;
  currentOwner = Object.freeze({ id: operationSequence, generation: authGeneration, kind, maskIdentity, reconcileKey });
  notifyRuntime();
  return currentOwner;
}

export function finishAuthOperation(owner: AuthOperationToken): boolean {
  if (!isCurrentAuthOperation(owner)) return false;
  currentOwner = null;
  notifyRuntime();
  return true;
}

export function runAsAuthOwner(owner: AuthOperationToken, effect: () => void): boolean {
  if (!isCurrentAuthOperation(owner)) return false;
  effect();
  return true;
}

export function classifyAuthRequest(path: string): AuthRequestCategory {
  const pathname = path.split("?", 1)[0]?.replace(/\/$/, "") || "/";
  if (pathname === "/auth/login") return "credential";
  if (pathname === "/auth/logout" || pathname === "/auth/logout-all") return "cookie-write";
  if (pathname === "/auth/me") return "session";
  if (PUBLIC_AUTH_PATHS.has(pathname)) return "public";
  return "protected";
}

export function shouldDispatchUnauthorized(category: AuthRequestCategory): category is UnauthorizedEventDetail["category"] {
  return category === "session" || category === "protected";
}

export class AuthWriteFrozenError extends Error {
  constructor() {
    super("认证状态同步中，请稍后重试");
    this.name = "AuthWriteFrozenError";
  }
}

export interface LoginSubmission { username_or_email: string; secretId: string; }
export function createLoginSubmission(usernameOrEmail: string, password: string): LoginSubmission {
  secretSequence += 1;
  const secretId = `login-${secretSequence.toString(36)}`;
  loginSecrets.set(secretId, password);
  return { username_or_email: usernameOrEmail, secretId };
}
export function readLoginSecret(secretId: string): string {
  const password = loginSecrets.get(secretId);
  if (password === undefined) throw new Error("登录凭据已释放，请重新输入");
  return password;
}
export function destroyLoginSecret(secretId: string): void { loginSecrets.delete(secretId); }

export interface AuthIntentResult<T> {
  intentId: number;
  generation: number;
  owner: AuthOperationToken;
  value: T;
}

export class AuthIntentError extends Error {
  readonly intentId: number;
  readonly generation: number;
  readonly owner: AuthOperationToken;
  readonly cause: unknown;
  constructor(cause: unknown, intentId: number, owner: AuthOperationToken) {
    super(cause instanceof Error ? cause.message : "认证请求失败");
    this.name = "AuthIntentError";
    this.intentId = intentId;
    this.generation = owner.generation;
    this.owner = owner;
    this.cause = cause;
  }
}

/** Cookie intent 立即取得 owner；HTTP 由浏览器级互斥严格串行。 */
export function enqueueAuthIntent<T>(
  kind: "login" | "logout",
  scope: string,
  execute: () => Promise<T>,
  maskIdentity = true,
): Promise<AuthIntentResult<T>> {
  const key = `${kind}:${scope}`;
  const existing = inFlightIntents.get(key);
  if (existing) return existing as Promise<AuthIntentResult<T>>;
  intentSequence += 1;
  const intentId = intentSequence;
  latestIntentId = intentId;
  const owner = beginAuthOperation("cookie-intent", maskIdentity);
  const lockId = `intent-${intentId.toString(36)}`;
  const result = cookieWriteRunner(lockId, execute)
    .then((value) => {
      if (!isCurrentAuthOperation(owner)) cookieStateDirty = true;
      return { intentId, generation: owner.generation, owner, value };
    })
    .catch((error: unknown) => { throw new AuthIntentError(error, intentId, owner); })
    .finally(() => {
      if (inFlightIntents.get(key) === result) inFlightIntents.delete(key);
    });
  inFlightIntents.set(key, result as Promise<AuthIntentResult<unknown>>);
  return result;
}

export function isLatestAuthIntent(intentId: number): boolean { return intentId === latestIntentId; }
export function claimAuthIntentSettlement(intentId: number, owner: AuthOperationToken): boolean {
  if (!isLatestAuthIntent(intentId) || !isCurrentAuthOperation(owner) || settledIntentId === intentId) return false;
  settledIntentId = intentId;
  return true;
}
export function authIntentFromError(error: unknown): AuthIntentError | null {
  return error instanceof AuthIntentError ? error : null;
}

export function registerAuthEpochPublisher(publisher: (epoch: string) => void): () => void {
  epochPublishers.add(publisher);
  return () => epochPublishers.delete(publisher);
}

export function publishAuthEpoch(owner: AuthOperationToken): string | null {
  if (!isCurrentAuthOperation(owner)) return null;
  epochSequence += 1;
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : epochSequence.toString(36);
  const epoch = `${Date.now().toString(36)}-${random}`;
  epochPublishers.forEach((publisher) => publisher(epoch));
  return epoch;
}

function ensurePendingReconcile(key: AuthReconcileKey, clearImmediately: boolean) {
  if (pendingReconcile) {
    pendingReconcile.clearImmediately ||= clearImmediately;
    if (key.startsWith("epoch:") || !pendingReconcile.key.startsWith("epoch:")) pendingReconcile.key = key;
    return pendingReconcile;
  }
  let resolve: () => void = () => undefined;
  const promise = new Promise<void>((done) => { resolve = done; });
  pendingReconcile = { key, clearImmediately, promise, resolve };
  return pendingReconcile;
}

async function startReconcile(key: AuthReconcileKey, clearImmediately: boolean): Promise<void> {
  if (!reconcileRunner) return;
  const owner = beginAuthOperation("reconcile", true, key);
  const promise = reconcileRunner(owner, { clearImmediately, fetch: true }).finally(() => {
    finishAuthOperation(owner);
    if (activeReconcile?.owner.id === owner.id) activeReconcile = null;
  });
  activeReconcile = { owner, promise };
  return promise;
}

export function registerAuthReconcileRunner(runner: AuthReconcileRunner): () => void {
  reconcileRunner = runner;
  return () => { if (reconcileRunner === runner) reconcileRunner = null; };
}

export function requestAuthReconciliation(key: AuthReconcileKey, clearImmediately: boolean): Promise<void> {
  if (currentOwner?.kind === "cookie-intent") {
    const pending = ensurePendingReconcile(key, clearImmediately);
    if (clearImmediately && reconcileRunner) void reconcileRunner(currentOwner, { clearImmediately: true, fetch: false });
    return pending.promise;
  }
  if (activeReconcile && isCurrentAuthOperation(activeReconcile.owner)) {
    if (activeReconcile.owner.reconcileKey !== key) return startReconcile(key, clearImmediately);
    if (clearImmediately && reconcileRunner) {
      void reconcileRunner(activeReconcile.owner, { clearImmediately: true, fetch: false });
    }
    return activeReconcile.promise;
  }
  return startReconcile(key, clearImmediately);
}

export async function recoverFailedAuthIntent(
  owner: AuthOperationToken,
  fallback: AuthReconcileRunner,
  forceReconcile = false,
): Promise<boolean> {
  if (!isCurrentAuthOperation(owner)) return false;
  const pending = pendingReconcile;
  pendingReconcile = null;
  const shouldReconcile = forceReconcile || cookieStateDirty || Boolean(pending);
  cookieStateDirty = false;
  if (shouldReconcile) await (reconcileRunner ?? fallback)(owner, { clearImmediately: true, fetch: true });
  pending?.resolve();
  return isCurrentAuthOperation(owner);
}

export function finishAuthIntent(owner: AuthOperationToken): boolean {
  if (!finishAuthOperation(owner)) return false;
  cookieStateDirty = false;
  const pending = pendingReconcile;
  pendingReconcile = null;
  if (pending) {
    void startReconcile(pending.key, pending.clearImmediately).finally(pending.resolve);
  }
  return true;
}

export function resetAuthCoordinatorForTests(): void {
  authGeneration = 0;
  operationSequence = 0;
  currentOwner = null;
  authRuntimeVersion = 0;
  secretSequence = 0;
  loginSecrets.clear();
  intentSequence = 0;
  latestIntentId = 0;
  cookieStateDirty = false;
  settledIntentId = 0;
  inFlightIntents.clear();
  cookieWriteRunner = runWithAuthCookieLock;
  epochSequence = 0;
  epochPublishers.clear();
  reconcileRunner = null;
  activeReconcile = null;
  pendingReconcile = null;
}

export function setCookieWriteRunnerForTests(runner: CookieWriteRunner): void { cookieWriteRunner = runner; }
export function loginSecretCountForTests(): number { return loginSecrets.size; }
