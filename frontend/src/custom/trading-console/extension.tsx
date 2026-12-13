import { lazy } from 'react'
import { Crosshair } from 'lucide-react'
import type { FrontendExtension } from '@/extensions/types'

export const TradingConsole = lazy(() => import('./Page').then(m => ({ default: m.TradingConsole })))

const extension: FrontendExtension = {
  id: 'official.trading-console',
  apiVersion: 1,
  routes: [
    { id: 'trading-console', path: '/trading-console', component: TradingConsole },
  ],
  navigation: [
    { id: 'trading-console', routeId: 'trading-console', label: '交易决策台', icon: Crosshair },
  ],
}

export default extension
