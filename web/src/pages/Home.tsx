import { useSuspenseQuery } from '@tanstack/react-query'
import { meQuery } from '../api'
import { Approvals } from '../components/Approvals'
import { KeyWarning } from '../components/KeyWarning'
import { LampSwitch } from '../components/LampSwitch'
import { Notices } from '../components/Notices'
import { SessionStrip } from '../components/SessionStrip'
import { Deadlines, Projects, Search } from '../components/Work'

export function Home() {
  const { data: me } = useSuspenseQuery(meQuery)
  return (
    <div className="flex flex-col gap-8">
      <h1 className="sr-only">Board</h1>
      <KeyWarning />
      <Approvals />
      <Notices />
      <SessionStrip />
      {me.is_admin && <LampSwitch />}
      <Search />
      <Deadlines />
      <Projects />
    </div>
  )
}
