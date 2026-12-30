// Optional, loopback-only OpenAI-compatible adapter for the Qwen GGUF baseline.
import { createServer } from 'node:http'
import {
  getLlama,
  LlamaChatSession,
} from '../.tools/node_modules/node-llama-cpp/dist/index.js'

const llama = await getLlama({ gpu: false, build: 'never' })
const model = await llama.loadModel({ modelPath: '.tools/qwen.gguf' })
const context = await model.createContext({ contextSize: 4096, threads: 6 })
const grammar = await llama.createGrammarForJsonSchema({
  type: 'object',
  properties: { evidence: { type: 'integer' }, answer: { type: 'string' } },
})
const plans = {
  supervise: await llama.createGrammarForJsonSchema({
    type: 'object',
    properties: {
      plan: { type: 'string', enum: ['policy+records>estimate', 'records'] },
    },
    required: ['plan'],
  }),
  split: await llama.createGrammarForJsonSchema({
    type: 'object',
    properties: {
      strategy: { type: 'string', enum: ['rows', 'paragraph'] },
      overlap: { type: 'integer' },
    },
    required: ['strategy', 'overlap'],
  }),
  review: await llama.createGrammarForJsonSchema({
    type: 'object',
    properties: { repair: { type: 'boolean' } },
    required: ['repair'],
  }),
}
let busy = false
createServer(async (req, res) => {
  if (req.method !== 'POST' || req.url !== '/v1/chat/completions')
    return res.writeHead(404).end()
  if (busy) return res.writeHead(429).end()
  busy = true
  let session
  try {
    let data = ''
    for await (const chunk of req.setEncoding('utf8')) {
      data += chunk
      if (data.length > 16000) throw new Error()
    }
    const body = JSON.parse(data)
    const sequence = context.getSequence()
    const initial = sequence.tokenMeter.getState()
    session = new LlamaChatSession({
      contextSequence: sequence,
      autoDisposeSequence: true,
    })
    const plan = Object.hasOwn(plans, body.task) ? plans[body.task] : null
    const input = plan
      ? body.messages.map((m) => m.content).join('\n')
      : body.messages.at(-1).content
    const content = await session.prompt(input, {
      grammar: plan || grammar,
      temperature: 0,
      maxTokens: Math.min(body.max_tokens || 80, 200),
    })
    res.setHeader('Content-Type', 'application/json')
    const used = sequence.tokenMeter.diff(initial)
    res.end(JSON.stringify({ usage: { prompt_tokens: used.usedInputTokens, completion_tokens: used.usedOutputTokens }, choices: [{ message: { content } }] }))
  } catch (error) {
    console.error(error.name)
    res.writeHead(500).end()
  } finally {
    session?.dispose()
    busy = false
  }
}).listen(18181, '127.0.0.1', () => console.log('Qwen ready'))
