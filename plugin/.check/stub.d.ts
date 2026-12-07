declare module "node:crypto" {
  export function createHash(algo: string): {
    update(s: string): { digest(enc: string): string }
  }
}
declare module "node:child_process" {
  export function execFile(...args: any[]): any
}
declare module "node:util" {
  export function promisify(fn: any): (...args: any[]) => Promise<any>
}
declare module "node:url" {
  export function fileURLToPath(url: URL | string): string
}
declare const process: { env: Record<string, string | undefined> }
declare module "@opencode-ai/plugin" {
  export type PluginInput = {
    client: unknown
    serverUrl: URL
    directory: string
    worktree: string
    $: unknown
  }
  export type PluginOptions = Record<string, unknown>
  export type Hooks = {
    tool?: Record<string, unknown>
  }
  export type Plugin = (input: PluginInput, options?: PluginOptions) => Promise<Hooks>
  export declare const tool: any
  export default any
}
