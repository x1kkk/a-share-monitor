import { createApp, h, onBeforeUnmount, onMounted, ref } from 'vue'
import App from './App.vue'
import ReviewPage from './ReviewPage.vue'
import DeviationPage from './DeviationPage.vue'
import FundFlowPage from './FundFlowPage.vue'
import { reviewRoute } from './reviewLogic.js'
import { deviationRoute } from './deviationLogic.js'
import { fundFlowRoute } from './fundFlowLogic.js'
import './style.css'
import './watchlist.css'

createApp({
  setup() {
    const route = ref(window.location.hash)
    const changePage = () => { route.value = window.location.hash }
    onMounted(() => window.addEventListener('hashchange', changePage))
    onBeforeUnmount(() => window.removeEventListener('hashchange', changePage))
    return () => h(fundFlowRoute(route.value) ? FundFlowPage : deviationRoute(route.value) ? DeviationPage : reviewRoute(route.value) ? ReviewPage : App)
  },
}).mount('#app')
