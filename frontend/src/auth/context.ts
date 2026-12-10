import { createContext, useContext } from 'react'
export interface User { user_id: string; username: string; imports_enabled?: boolean }
interface Account { user: User | null; logout: () => Promise<void> }
export const AccountContext = createContext<Account>({ user: null, logout: async () => {} })
export const useAccount = () => useContext(AccountContext)
