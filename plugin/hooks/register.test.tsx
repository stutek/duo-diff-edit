import { expect, mock, test } from 'claude-code/testing'

const BAND = {
  plugin: 'duo-diff-edit',
  component: 'AbovePrompt',
  requestId: 'band',
  props: { hasSurvey: false, isWorking: false },
} as const

const M = (role: 'user' | 'assistant', text: string, toolResult = false) =>
  ({ role, text, toolUses: [], ...(toolResult && { toolResults: [{}] }) })

type On = Parameters<Parameters<typeof test>[1]>[1]
type Engine = Parameters<Parameters<typeof test>[1]>[0]

// The test engine resolves a path on the host: on Windows /home/me/a.md arrives as D:\home\me\a.md. The test files
// are POSIX, so the mocks below compare and record the path the mod wrote (drive and backslashes taken off).
const posix = (p: string) => p.replace(/^[A-Za-z]:(?=[\\/])/, '').replace(/\\/g, '/')

// The world beneath the mod: env, existing files, and a record of any file it writes (a click must write none).
const setup = (on: On, env: Record<string, string>, exists: string[], messages: () => unknown[]) => {
  const w = { written: [] as { path: string, text: string }[], present: new Set<string>(), toasts: [] as string[], prompts: [] as string[] }
  const clock = mock.clock(on, { now: 42 })
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  on('session.root', () => ({ value: '/home/me/project' }))
  on('env.get', (_, e) => ({ value: env[(e as { name: string }).name] }))
  on('fs.stat', (_, e) => {
    if (!exists.includes(posix((e as { path: string }).path))) throw new Error('ENOENT')
    return { value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false } }
  })
  on('fs.write', (_, e) => {
    const x = { ...(e as { path: string, text: string }), path: posix((e as { path: string }).path) }
    w.written.push(x)
    w.present.add(x.path)
    return { value: undefined }
  })
  on('fs.exists', (_, e) => {
    const p = posix((e as { path: string }).path)
    return { value: w.present.has(p) || exists.includes(p) }
  })
  on('ui.toast', (_, e) => {
    w.toasts.push((e as { text: string }).text)
    return { value: undefined }
  })
  on('command.run', (_, e) => {   // the command a click runs, as the person would type it
    const x = e as { command: string, args: string }
    w.prompts.push(`/${x.command} ${x.args}`)
    return { text: '' }
  })
  on('session.messages', () => ({ value: messages() }))
  on('turn.complete', () => ({ text: '' }) as never)
  on('session.start', (_, e) => ({ cwd: (e as { cwd: string }).cwd }))
  return { ...w, clock }
}

const complete = ($: Engine) =>
  $.turn.complete({ answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'completed' } as never)

const buttons = async ($: Engine) => {
  const band = await $.ui.mount({ ...BAND, surface: 'vscode' })
  const labels = (await band.findAll({ type: 'Button' })).map((x) => x.text)
  return { band, labels }
}

test('band: files of the last answer with files; kept on an answer without files; rebuilt at session start', async ($, on) => {
  let messages = [
    M('user', 'before'),
    M('assistant', 'Old [x.md](x.md).'),
    M('user', 'next'),
    M('assistant', 'First [SKILL.md](plugin/skills/duo-diff-edit/SKILL.md).'),
    M('user', '', true),
    M('assistant', 'Done [README.md](README.md#L9), `~/notes/todo.md`, `missing.md`, `$XDG_RUNTIME_DIR/duo-diff-edit/`.'),
  ]
  const w = setup(on, { HOME: '/home/me', XDG_RUNTIME_DIR: '/run/user/1000' },
    ['/home/me/project/plugin/skills/duo-diff-edit/SKILL.md', '/home/me/project/README.md', '/home/me/notes/todo.md', '/home/me/project/x.md'],
    () => messages)

  await complete($)
  let { band, labels } = await buttons($)
  expect(labels).toEqual(['🖋️🖋️ SKILL.md', '🖋️🖋️ README.md', '🖋️🖋️ todo.md (notes)'])   // outside the root: no repository, its folder
  await band.press({ key: 'diff:/home/me/project/README.md' })
  expect(w.written).toEqual([])   // no mailbox: only the skill's agent opens the diff, with duo_meld.py
  await band.unmount()

  messages = [...messages, M('user', 'thanks'), M('assistant', 'You are welcome.')]   // an answer without files
  await complete($)
  ;({ band, labels } = await buttons($))
  expect(labels).toEqual(['🖋️🖋️ SKILL.md', '🖋️🖋️ README.md', '🖋️🖋️ todo.md (notes)'])
  await band.unmount()

  await $.session.start({ cwd: '/home/me/project', surface: 'vscode', isInteractive: true } as never)
  ;({ band, labels } = await buttons($))
  expect(labels).toEqual(['🖋️🖋️ SKILL.md', '🖋️🖋️ README.md', '🖋️🖋️ todo.md (notes)'])
  await band.unmount()
})

test('band: a file of another project names that project', async ($, on) => {
  const messages = [M('user', 'go'), M('assistant', 'See [a.md](a.md) and `/home/me/Projects/Other/docs/b.md`.')]
  setup(on, { XDG_RUNTIME_DIR: '/run/user/1000' },
    ['/home/me/project/a.md', '/home/me/Projects/Other/docs/b.md', '/home/me/Projects/Other/.git'], () => messages)
  await complete($)
  const { band, labels } = await buttons($)
  expect(labels).toEqual(['🖋️🖋️ a.md', '🖋️🖋️ b.md (Other)'])   // the repository's folder, not docs/
  await band.unmount()
})

test('band: no button for a link that decodes to control characters or does not decode', async ($, on) => {
  const messages = [M('user', 'go'), M('assistant', 'See [x](a.md%0Agit%20/etc/passwd), [y](b%E0%A4%A.md) and [z](c.md).')]
  setup(on, { XDG_RUNTIME_DIR: '/run/user/1000' },
    ['/home/me/project/a.md\ngit /etc/passwd', '/home/me/project/b%E0%A4%A.md', '/home/me/project/c.md'], () => messages)
  await complete($)
  const { band, labels } = await buttons($)
  expect(labels).toEqual(['🖋️🖋️ c.md'])
  await band.unmount()
})

test('band: without the skill option a click writes nothing and says to set the skill', async ($, on) => {
  const messages = [M('user', 'go'), M('assistant', 'See [a.md](a.md).')]
  const w = setup(on, { XDG_RUNTIME_DIR: '/run/user/1000' }, ['/home/me/project/a.md'], () => messages)
  await complete($)
  const { band } = await buttons($)
  await band.press({ key: 'diff:/home/me/project/a.md' })
  expect(w.written).toEqual([])
  expect(w.prompts).toEqual([])
  expect(w.toasts.at(-1)).toContain('no skill is set')
  await band.unmount()
})

test('band: with the skill option a click also starts that skill for the file', { options: { skill: 'turbo-pregled' } }, async ($, on) => {
  const messages = [M('user', 'go'), M('assistant', 'See [a.md](a.md) and [b c.md](b%20c.md).')]
  const w = setup(on, { XDG_RUNTIME_DIR: '/run/user/1000' }, ['/home/me/project/a.md', '/home/me/project/b c.md'], () => messages)
  await complete($)
  const { band } = await buttons($)
  await band.press({ key: 'diff:/home/me/project/a.md' })
  expect(w.written).toEqual([])
  expect(w.prompts).toEqual(['/turbo-pregled /home/me/project/a.md'])

  await band.press({ key: 'diff:/home/me/project/b c.md' })   // spaces: the path goes in double quotes, as one path
  expect(w.prompts).toEqual(['/turbo-pregled /home/me/project/a.md', '/turbo-pregled "/home/me/project/b c.md"'])
  await band.unmount()
})

test('band: a skill option that is no skill name starts nothing', { options: { skill: 'do this now' } }, async ($, on) => {
  const messages = [M('user', 'go'), M('assistant', 'See [a.md](a.md).')]
  const w = setup(on, { XDG_RUNTIME_DIR: '/run/user/1000' }, ['/home/me/project/a.md'], () => messages)
  await complete($)
  const { band } = await buttons($)
  await band.press({ key: 'diff:/home/me/project/a.md' })
  expect(w.prompts).toEqual([])
  expect(w.toasts.at(-1)).toContain('is not a skill name')
  await band.unmount()
})
