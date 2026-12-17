import {
  ElAlert, ElButton, ElConfigProvider, ElDialog, ElDropdown, ElDropdownItem,
  ElDropdownMenu, ElInput, ElOption, ElPagination, ElSelect,
} from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import { createApp, h } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import { pinia } from './api'
import TicketList from './TicketList.vue'
import TicketDetail from './TicketDetail.vue'
import DiagnosisDetail from './DiagnosisDetail.vue'
import Knowledge from './Knowledge.vue'
import Approvals from './Approvals.vue'
import Dashboard from './Dashboard.vue'
import './style.css'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', redirect: '/tickets' },
    { path: '/dashboard', name: 'dashboard', component: Dashboard },
    { path: '/knowledge', name: 'knowledge', component: Knowledge },
    { path: '/approvals', name: 'approvals', component: Approvals },
    { path: '/tickets', name: 'tickets', component: TicketList },
    { path: '/tickets/:id', name: 'ticket', component: TicketDetail },
    { path: '/diagnostics/:id', name: 'diagnosis', component: DiagnosisDetail },
    { path: '/:pathMatch(.*)*', redirect: '/tickets' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

const app = createApp({ render: () => h(ElConfigProvider, { locale: zhCn }, () => h(App)) })
for (const [name, component] of Object.entries({
  ElAlert, ElButton, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu,
  ElInput, ElOption, ElPagination, ElSelect,
})) app.component(name, component)
app.use(pinia).use(router).mount('#app')
