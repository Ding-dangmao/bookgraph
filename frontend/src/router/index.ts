import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/books' },
    {
      path: '/books',
      name: 'books',
      component: () => import('../views/BooksView.vue'),
    },
    {
      path: '/reader',
      name: 'reader',
      component: () => import('../views/ReaderView.vue'),
    },
    {
      path: '/reader/:bookId',
      name: 'reader-book',
      component: () => import('../views/ReaderView.vue'),
    },
    {
      path: '/explore',
      name: 'explore',
      component: () => import('../views/ExploreView.vue'),
    },
    {
      path: '/images',
      name: 'images',
      component: () => import('../views/ImageSearchView.vue'),
    },
    {
      path: '/vision-queue',
      name: 'vision-queue',
      component: () => import('../views/VisionQueueView.vue'),
    },
    {
      path: '/graph',
      name: 'graph',
      component: () => import('../views/GraphView.vue'),
    },
    {
      path: '/entities',
      name: 'entities',
      component: () => import('../views/EntityView.vue'),
    },
    {
      path: '/tasks',
      name: 'tasks',
      component: () => import('../views/TasksView.vue'),
    },
    {
      path: '/models',
      name: 'models',
      component: () => import('../views/ModelsView.vue'),
    },
    {
      path: '/model-settings',
      name: 'model-settings',
      component: () => import('../views/ModelSettingsView.vue'),
    },
  ],
})

export default router
