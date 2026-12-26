/** Push needs HTTPS (or localhost), and on iPhone and iPad a board opened from the home screen. */
export const canPush = () => 'serviceWorker' in navigator && 'PushManager' in window

export async function subscribe(key: string) {
  if ((await Notification.requestPermission()) !== 'granted')
    throw new Error("Notifications are blocked. Allow them in the browser's site settings.")
  await navigator.serviceWorker.register('/sw.js')
  const { pushManager } = await navigator.serviceWorker.ready
  const options = { userVisibleOnly: true, applicationServerKey: key }
  const subscription = await pushManager.subscribe(options).catch(async (error: unknown) => {
    // Signed up with an older key of this server: the browser wants that one ended first.
    const old = await pushManager.getSubscription()
    if (!old) throw error
    await old.unsubscribe()
    return pushManager.subscribe(options)
  })
  const { endpoint, keys } = subscription.toJSON()
  return { endpoint, p256dh: keys?.p256dh, auth: keys?.auth }
}

/** "Firefox on Android": enough to tell your own browsers apart in the list. */
export function browserName(agent = navigator.userAgent): string {
  const find = (names: [RegExp, string][]) => names.find(([test]) => test.test(agent))?.[1]
  const browser = find([
    [/Edg/, 'Edge'],
    [/Firefox|FxiOS/, 'Firefox'],
    [/Chrome|CriOS/, 'Chrome'],
    [/Safari/, 'Safari'],
  ])
  const system = find([
    [/iPhone/, 'iPhone'],
    [/iPad/, 'iPad'],
    [/Android/, 'Android'],
    [/Windows/, 'Windows'],
    [/Mac/, 'Mac'],
    [/Linux/, 'Linux'],
  ])
  return `${browser ?? 'Browser'}${system ? ` on ${system}` : ''}`
}
