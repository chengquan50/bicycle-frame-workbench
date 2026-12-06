import { readFile } from 'node:fs/promises'

// The headless runner creates the Agent after all siblings finish mounting.
// Validate the actual registry before the first model request (also on resume).
export const name = 'frame-tool-catalog'
export const inject = ['tools', 'llm', 'attachments']
export function apply(ctx, config) {
  const expected = [...config.expected].sort()
  let owner
  let lastChunk = -Infinity
  // Admit the images into the same durable user message as the text prompt.
  // The official adapter owns resizing, file transport and reuse on resume.
  let pending = config.images ?? []
  ctx.on('agent/pre-step', async ({ agent }, next) => {
    const decision = await next()
    if (agent !== owner || !pending.length || decision.kind !== 'enter') return decision
    const message = decision.messages.find(m => m.source.kind === 'user')
    if (!message) return decision
    const uploads = []
    for (const item of pending) {
      uploads.push({
        type: 'image', data: await readFile(item.path, 'base64'), mediaType: item.mime, name: item.name,
      })
    }
    const images = await ctx.attachments.admitPromptContent(uploads)
    pending = []
    return { ...decision, messages: decision.messages.map(m => m === message
      ? { ...m, content: [...m.content, ...images] } : m) }
  }, { global: true })
  // Headless --json publishes assistant messages only once the step commits.
  // Forward lifecycle markers, never the contents of reasoning or streamed arguments.
  function pulse(phase, turn, step, retry) {
    process.stdout.write(JSON.stringify({ type: 'frame_progress', phase, turn, step, retry }) + '\n')
  }
  ctx.on('agent/assistant-stream', ({ agent, frame }) => {
    if (agent !== owner) return
    if (frame.type === 'start') {
      lastChunk = -Infinity
      pulse('provider_start', frame.turn, frame.step)
    } else if (frame.type === 'chunk') {
      const now = performance.now()
      if (now - lastChunk >= 4000) {
        lastChunk = now
        pulse('provider_chunk', frame.turn, frame.step)
      }
    } else if (frame.type === 'end') {
      pulse('provider_end', frame.turn, frame.step)
    }
  }, { global: true })
  ctx.on('session/event', (session, event) => {
    if (session !== owner?.session) return
    if (event.type === 'llm/retry' || event.type === 'llm/retry-started') {
      const { turn, step, retry } = event.data
      pulse(event.type === 'llm/retry' ? 'retry_wait' : 'retry_start', turn, step, retry)
    }
  }, { global: true })
  ctx.on('agent/created', async ({ agent }) => {
    const names = ctx.tools.definitions(agent).map(def => def.name).sort()
    if (names.length !== expected.length || names.some((name, i) => name !== expected[i])) {
      throw new Error('车架工具目录加载失败：' + names.join(', '))
    }
    owner = agent
    // demo_v6 stores the Flash alias. Resolve it against the official provider's
    // current catalog on this authenticated route, just as the reference host does.
    const selected = agent.model.current()
    if (selected?.provider === 'deepseek-official' && selected.model === 'deepseek-flash') {
      const models = await ctx.llm.listModels(selected.provider)
      if (!models.some(m => m.id === selected.model)) {
        const flash = models.find(m => m.id === 'deepseek-v4-flash') ?? models.find(m => /flash/i.test(m.id))
        if (!flash) throw new Error('当前 DeepSeek 官方模型目录中没有可用的 Flash 模型。')
        agent.model.select({ ...selected, model: flash.id })
      }
    }
  }, { global: true })
}
