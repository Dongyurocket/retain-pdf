// 兼容导出：一等组件已迁至 BookCard.tsx，自动透传所有新增收藏/多标签/上下文菜单 props。
// 新代码请 import { BookCard } from "../shell/BookCard.jsx" 或 library/index.js。

export {
  BookCard as RecentJobCard,
  cardSignatureOf,
  getCardRenderCountForTests,
  resetCardRenderCountsForTests,
} from "./BookCard.jsx";

export type {
  BookCardProps as RecentJobCardProps,
  CategoriesLookup,
} from "./BookCard.jsx";
