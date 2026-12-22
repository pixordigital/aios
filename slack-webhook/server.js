const express = require('express');
const crypto = require('crypto');
const { execSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const app = express();
app.use(express.raw({ type: 'application/json' }));

const SIGNING_SECRET = process.env.SLACK_SIGNING_SECRET;
const BOT_TOKEN = process.env.SLACK_BOT_TOKEN;
const OPENCODE_DIR = process.env.OPENCODE_DIR || '/opt/pixor_aios';
const PORT = process.env.PORT || 3000;

if (!SIGNING_SECRET || !BOT_TOKEN) {
  console.error('ERROR: SLACK_SIGNING_SECRET and SLACK_BOT_TOKEN required');
  process.exit(1);
}

function verifySlack(req) {
  const timestamp = req.headers['x-slack-request-timestamp'];
  const signature = req.headers['x-slack-signature'];
  if (!timestamp || !signature) return false;
  if (Math.abs(Date.now() / 1000 - timestamp) > 300) return false;
  const base = `v0:${timestamp}:${req.body}`;
  const hash = 'v0=' + crypto.createHmac('sha256', SIGNING_SECRET).update(base).digest('hex');
  return crypto.timingSafeEqual(Buffer.from(signature), Buffer.from(hash));
}

const MEMORY_DIR = path.join(OPENCODE_DIR, '.agent-memory');
fs.mkdirSync(MEMORY_DIR, { recursive: true });

function getThreadMemory(channel, threadTs) {
  const file = path.join(MEMORY_DIR, `${channel}_${threadTs}.json`);
  if (fs.existsSync(file)) return JSON.parse(fs.readFileSync(file, 'utf8'));
  return { history: [], context: {} };
}

function saveThreadMemory(channel, threadTs, memory) {
  const file = path.join(MEMORY_DIR, `${channel}_${threadTs}.json`);
  fs.writeFileSync(file, JSON.stringify(memory, null, 2));
}

function routeToAgent(text) {
  const lower = text.toLowerCase();
  if (lower.includes('investigate') || lower.includes('find') || lower.includes('search') || lower.includes('architecture') || lower.includes('how does') || lower.includes('where is'))
    return 'explore';
  if (lower.includes('review') || lower.includes('pr') || lower.includes('over-engineer') || lower.includes('security') || lower.includes('audit'))
    return 'cavecrew-reviewer';
  if (lower.includes('build') || lower.includes('implement') || lower.includes('create') || lower.includes('fix') || lower.includes('edit') || lower.includes('refactor'))
    return 'cavecrew-builder';
  return 'general';
}

async function postToSlack(channel, text, threadTs) {
  const body = { channel, text };
  if (threadTs) body.thread_ts = threadTs;
  const res = await fetch('https://slack.com/api/chat.postMessage', {
    method: 'POST',
    headers: { 'Authorization': `Bearer ${BOT_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
  const data = await res.json();
  if (!data.ok) console.error('Slack post failed:', data.error);
  return data;
}

app.post('/slack/events', async (req, res) => {
  if (!verifySlack(req)) return res.status(401).send('Invalid signature');

  const event = JSON.parse(req.body);

  if (event.challenge) return res.json({ challenge: event.challenge });

  const slackEvent = event.event;
  if (!slackEvent) return res.status(200).send('OK');

  if (slackEvent.type === 'app_mention' || (slackEvent.type === 'message' && slackEvent.subtype !== 'bot_message')) {
    const { text, channel, user, thread_ts, ts, subtype } = slackEvent;
    if (subtype === 'bot_message' || subtype === 'message_changed') return res.status(200).send('OK');

    const threadTs = thread_ts || ts;
    const cleanText = text.replace(/<@[A-Z0-9]+>/g, '').trim();

    await postToSlack(channel, `🤖 Received. Routing to team...`, threadTs);

    const memory = getThreadMemory(channel, threadTs);
    memory.history.push({ role: 'user', content: cleanText, ts: Date.now(), user });

    const contextPrompt = `
Thread context (last 10):
${memory.history.slice(-10).map(h => `${h.role}: ${h.content}`).join('\n')}

Current request: ${cleanText}

You are the team lead. Available agents:
- @investigator (explore): code search, architecture, "how does X work", find files
- @builder (cavecrew-builder): 1-2 file edits, implementation, bug fixes
- @reviewer (cavecrew-reviewer): PR review, over-engineering hunt, security audit
- @general: multi-step tasks, research, planning

Decide: which agent(s) needed? Reply with plan, then I'll delegate.
For delegation, output lines like: DELEGATE:agent_name:prompt_here
`.trim();

    try {
      const result = execSync(`opencode run --subagent general --prompt "${contextPrompt.replace(/"/g, '\\"').replace(/\n/g, '\\n')}"`, {
        cwd: OPENCODE_DIR,
        encoding: 'utf8',
        timeout: 120000,
        env: { ...process.env, OPENCODE_DIR }
      });

      const lines = result.split('\n');
      for (const line of lines) {
        if (line.startsWith('DELEGATE:')) {
          const [_, agent, prompt] = line.split(':', 3);
          if (agent && prompt) {
            await postToSlack(channel, `🔄 Delegating to \`${agent.trim()}\`...`, threadTs);
            try {
              const subResult = execSync(`opencode run --subagent ${agent.trim()} --prompt "${prompt.trim().replace(/"/g, '\\"').replace(/\n/g, '\\n')}"`, {
                cwd: OPENCODE_DIR,
                encoding: 'utf8',
                timeout: 180000
              });
              await postToSlack(channel, `\`${agent.trim()}\` done:\n\`\`\`${subResult.slice(0, 3000)}\`\`\``, threadTs);
            } catch (subErr) {
              await postToSlack(channel, `❌ \`${agent.trim()}\` error: ${subErr.message}`, threadTs);
            }
          }
        }
      }

      await postToSlack(channel, result.slice(0, 3500), threadTs);
      memory.history.push({ role: 'assistant', content: result.slice(0, 5000), ts: Date.now() });
      saveThreadMemory(channel, threadTs, memory);

    } catch (err) {
      await postToSlack(channel, `❌ Error: ${err.message}`, threadTs);
    }
  }

  res.status(200).send('OK');
});

app.get('/health', (req, res) => res.json({ ok: true }));

app.listen(PORT, '0.0.0.0', () => console.log(`Slack webhook listening on :${PORT}`));
