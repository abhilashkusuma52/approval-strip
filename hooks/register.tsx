import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Ask } from '../types'

// hooks/wait.py, run by the session that needs a permission, writes
// `<id>.ask.json` and waits for `<id>.answer.json`. This module draws the asks
// of the other sessions and writes the answer of a press. No model is called.
const POLL_MS = 1500
const STALE_MS = 20_000
const SHORT = 300

const asks = atom({ plugin: 'approvals', key: 'asks' } as const, [], {
  shape: 'asks-2',
})
const opened = atom({ plugin: 'approvals', key: 'opened' } as const, '', {
  shape: 'opened-2',
})
const hidden = atom({ plugin: 'approvals', key: 'hidden' } as const, [], {
  shape: 'hidden-1',
})

const folder = async ($: EngineInterface) =>
  `${await $.env.get('HOME')}/.claude/approvals`

const others = async ($: EngineInterface): Promise<Ask[]> => {
  const root = await folder($)
  if (!(await $.fs.exists(root))) return []
  const me = await $.session.id()
  // The id above changes with /clear; the app's stays.
  const app = await $.env.get('CLAUDE_CODE_HOST_SESSION_ID')
  const now = await $.clock.now()
  const found: Ask[] = []

  for (const file of await $.fs.list(root)) {
    const isWaiting =
      file.name.endsWith('.ask.json') && now - file.mtimeMs < STALE_MS
    if (!isWaiting) continue
    try {
      const ask = JSON.parse(await $.fs.read(`${root}/${file.name}`)) as Ask
      const isOwn =
        ask.sessionId === me || (!!ask.appSession && ask.appSession === app)
      if (!isOwn) found.push(ask)
    } catch {
      // Answered between the listing and the read.
    }
  }

  return found.sort((a, b) => a.id.localeCompare(b.id))
}

const refresh = async ($: EngineInterface) => {
  const found = await others($)
  const shown = await read($, asks)
  const ids = (list: readonly Ask[]) => list.map(ask => ask.id).join()
  if (ids(found) !== ids(shown)) await update($, asks, () => found)
}

const answer = async (
  $: EngineInterface,
  ask: Ask,
  behavior: 'allow' | 'deny',
) => {
  // The text goes along: wait.py takes the answer only for what was shown.
  const reply = JSON.stringify({ behavior, text: ask.text })
  const path = `${await folder($)}/${ask.id}.answer.json`
  await $.fs.write(path, reply, { ifVersion: 0 })
  await update($, asks, list => list.filter(one => one.id !== ask.id))
}

// The file is plain data, so only a well-formed id ever becomes a link.
const link = (ask: Ask) =>
  /^local_[0-9a-f-]{36}$/.test(ask.appSession ?? '')
    ? `claude://claude.ai/epitaxy/${ask.appSession}`
    : undefined

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    $.clock.every(POLL_MS, () => refresh($).catch(() => undefined))

    return started
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const away = await read($, hidden)
    const list = (await read($, asks)).filter(ask => !away.includes(ask.id))
    if (list.length === 0 || e.props.hasSurvey) return next(e)

    const shownWhole = await read($, opened)
    const { Box, Button, Text } = $.ui.resolve(e)

    return (
      <Box flexDirection="column" gap={1}>
        <Text bold>Waiting for you in other sessions: {list.length}</Text>
        {list.map(ask => {
          const isLong = ask.text.length > SHORT
          const isWhole = !isLong || shownWhole === ask.id
          const canAnswer = !ask.isQuestion && !ask.isLocked
          const url = link(ask)
          const note = ask.isQuestion
            ? 'It has a question. Open that session to answer.'
            : ask.isLocked
              ? 'On your locked list. Open that session to approve.'
              : ask.isCut
                ? 'Too long to show here. Open that session to allow it.'
                : ''

          return (
            <Box flexDirection="column">
              <Text>
                <Text bold>{ask.session}</Text> wants {ask.tool}
                {ask.about && `: ${ask.about}`}
              </Text>
              {note && <Text>{note}</Text>}
              {/* Above the command, so a long one never pushes them away. */}
              <Box gap={1}>
                {canAnswer && isWhole && !ask.isCut && (
                  <Button
                    key={`allow-${ask.id}`}
                    label="Allow"
                    variant="primary"
                    onPress={() => answer($, ask, 'allow')}
                  />
                )}
                {canAnswer && (
                  <Button
                    key={`deny-${ask.id}`}
                    label="Deny"
                    onPress={() => answer($, ask, 'deny')}
                  />
                )}
                {isLong && !ask.isQuestion && (
                  <Button
                    key={`show-${ask.id}`}
                    label={isWhole ? 'Show less' : 'Show all'}
                    onPress={() =>
                      update($, opened, () => (isWhole ? '' : ask.id))
                    }
                  />
                )}
                {url && (
                  <Button
                    key={`open-${ask.id}`}
                    label="Open session"
                    variant={canAnswer && !ask.isCut ? 'secondary' : 'primary'}
                    onPress={() => $.process.run(['/usr/bin/open', url])}
                  />
                )}
                <Button
                  key={`hide-${ask.id}`}
                  label="Hide"
                  onPress={() =>
                    update($, hidden, ids => [...ids, ask.id].slice(-200))
                  }
                />
              </Box>
              {!ask.isQuestion && (
                <Text dimColor>
                  {isWhole ? ask.text : `${ask.text.slice(0, SHORT)}...`}
                </Text>
              )}
            </Box>
          )
        })}
      </Box>
    )
  })
}
