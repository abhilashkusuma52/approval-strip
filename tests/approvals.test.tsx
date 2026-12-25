import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

import type { Ask } from '../types'

const BAND = {
  plugin: 'approvals',
  component: 'AbovePrompt',
  requestId: 'approvals',
  surface: 'desktop',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 40,
    bodyColumns: 80,
    scroll: { offset: 0, bodyRows: 40 },
    view: {},
  },
} as const

const ask = (over: Partial<Ask> = {}): Ask => ({
  id: 'a1',
  sessionId: 'other',
  session: 'Fix login (webshop)',
  tool: 'Bash',
  about: 'Push the branch',
  text: 'git push',
  isCut: false,
  isQuestion: false,
  isLocked: false,
  ...over,
})

const ROOT = '/home/me/.claude/approvals'

/** The folder of waiting checks, each with its age in milliseconds. */
const world = async (
  $: Engine,
  on: On,
  waiting: readonly (readonly [Ask, number])[],
) => {
  const written = new Map<string, string>()
  const ran: (readonly string[])[] = []
  on('process.run', (_, e) => {
    ran.push(e.argv)
    return { value: { exitCode: 0, stdout: '', stderr: '' } as never }
  })
  mock.env(on, {
    HOME: '/home/me',
    CLAUDE_CODE_HOST_SESSION_ID: 'local_mine',
  })
  const clock = mock.clock(on, { now: 100_000 })
  on('session.id', () => ({ value: 'me' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('fs.exists', () => ({ value: true }))
  on('fs.list', () => ({
    value: waiting.map(([one, age]) => ({
      name: `${one.id}.ask.json`,
      kind: 'file' as const,
      size: 1,
      mtimeMs: 100_000 - age,
      isLink: false,
    })),
  }))
  on('fs.read', (_, e) => ({
    value: JSON.stringify(
      waiting.find(([one]) => e.path === `${ROOT}/${one.id}.ask.json`)?.[0],
    ) as never,
  }))
  on('fs.write', (_, e) => {
    written.set(e.path, e.text)
    return { value: { isSet: true, version: 1 } as never }
  })
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: false })
  await clock.advance(1600)

  return { ui: await $.ui.mount(BAND), written, ran }
}

test('lists other sessions only, and Allow answers the text shown', async ($, on) => {
  const { ui, written } = await world($, on, [
    [ask(), 0],
    [ask({ id: 'mine', sessionId: 'me', text: 'my own' }), 0],
    [ask({ id: 'cleared', appSession: 'local_mine', text: 'my old id' }), 0],
    [ask({ id: 'old', text: 'stale one' }), 60_000],
  ])
  expect(await ui.find({ type: 'Text', text: /git push/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /my own/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /my old id/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /stale one/ })).toBeUndefined()

  await ui.press({ key: 'allow-a1' })
  expect(JSON.parse(written.get(`${ROOT}/a1.answer.json`) ?? '{}')).toEqual({
    behavior: 'allow',
    text: 'git push',
  })
  expect(await ui.find({ key: 'allow-a1' })).toBeUndefined()
  await ui.unmount()
})

test('a long command must be opened before Allow', async ($, on) => {
  const { ui } = await world($, on, [[ask({ text: 'x'.repeat(500) }), 0]])
  expect(await ui.find({ key: 'allow-a1' })).toBeUndefined()
  await ui.press({ key: 'show-a1' })
  expect(await ui.find({ key: 'allow-a1' })).toBeDefined()
  await ui.press({ key: 'show-a1' })
  expect(await ui.find({ key: 'allow-a1' })).toBeUndefined()
  await ui.unmount()
})

test('the longest command still draws whole, with Allow', async ($, on) => {
  const line = 'echo "a\\b" && cat <<\'E\'\n'
  const text = `${line.repeat(2000).slice(0, 29_990)}\nTHE END`
  const { ui } = await world($, on, [
    [ask({ text }), 0],
    [ask({ id: 'a2', text }), 0],
  ])
  for (const id of ['a1', 'a2']) {
    await ui.press({ key: `show-${id}` })
    expect(await ui.find({ type: 'Text', text: /THE END/ })).toBeDefined()
    expect(await ui.find({ key: `allow-${id}` })).toBeDefined()
  }
  // One at a time, so the drawing stays within its limit.
  expect(await ui.find({ key: 'allow-a1' })).toBeUndefined()
  await ui.unmount()
})

test('Hide takes one check away and answers nothing', async ($, on) => {
  const { ui, written } = await world($, on, [
    [ask(), 0],
    [ask({ id: 'locked', isLocked: true }), 0],
  ])
  await ui.press({ key: 'hide-a1' })
  expect(await ui.find({ key: 'hide-a1' })).toBeUndefined()
  expect(await ui.find({ key: 'hide-locked' })).toBeDefined()
  await ui.press({ key: 'hide-locked' })
  expect(await ui.find({ type: 'Text', text: /engine/ })).toBeDefined()
  expect(written.size).toBe(0)
  await ui.unmount()
})

test('locked, cut and question checks never offer Allow', async ($, on) => {
  const { ui } = await world($, on, [
    [ask({ id: 'locked', isLocked: true }), 0],
    [ask({ id: 'cut', isCut: true }), 0],
    [ask({ id: 'question', isQuestion: true }), 0],
  ])
  for (const id of ['locked', 'cut', 'question']) {
    expect(await ui.find({ key: `allow-${id}` })).toBeUndefined()
  }
  expect(await ui.find({ key: 'deny-locked' })).toBeUndefined()
  expect(await ui.find({ key: 'deny-cut' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /locked list/ })).toBeDefined()
  await ui.unmount()
})

test('Open session opens that session, for a well-formed id only', async ($, on) => {
  const appSession = 'local_00000000-0000-4000-8000-000000000001'
  const { ui, ran, written } = await world($, on, [
    [ask({ id: 'locked', isLocked: true, appSession }), 0],
    [ask({ id: 'bad', appSession: 'local_x/../../evil' }), 0],
    [ask({ id: 'terminal', appSession: '' }), 0],
  ])
  expect(await ui.find({ key: 'open-bad' })).toBeUndefined()
  expect(await ui.find({ key: 'open-terminal' })).toBeUndefined()
  await ui.press({ key: 'open-locked' })
  expect(ran).toEqual([
    ['/usr/bin/open', `claude://claude.ai/epitaxy/${appSession}`],
  ])
  expect(written.size).toBe(0)
  await ui.unmount()
})

test('nothing waiting draws nothing of its own', async ($, on) => {
  const { ui } = await world($, on, [])
  expect(await ui.find({ type: 'Text', text: /engine/ })).toBeDefined()
  await ui.unmount()
})
