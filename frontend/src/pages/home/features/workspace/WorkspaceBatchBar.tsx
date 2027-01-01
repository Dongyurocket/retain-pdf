import { Star, Tags, Trash2 } from "lucide-react";
import { CategoryPickerPopover, type CategoryPickerBatchProps } from "./CategoryPickerPopover.jsx";

export interface WorkspaceBatchBarProps {
  batchMode: boolean;
  selectedCount: number;
  allSelected: boolean;
  allFavorited: boolean;
  selectedCounts: CategoryPickerBatchProps["selectedCounts"];
  onToggleBatchMode: () => void;
  onToggleSelectAll: () => void;
  onBatchFavorite: (favorite: boolean) => void;
  onBatchToggleCategory: CategoryPickerBatchProps["onBatchToggleCategory"];
  onBatchDelete: () => void;
}

export function WorkspaceBatchBar(props: WorkspaceBatchBarProps) {
  if (!props.batchMode) return null;
  const disabled = !props.selectedCount;
  return (
    <div className="ws-batch" role="group" aria-label="批量操作">
      <button type="button" onClick={props.onToggleBatchMode}>取消</button>
      <strong aria-live="polite">已选 {props.selectedCount} 项</strong>
      <button type="button" onClick={props.onToggleSelectAll}>{props.allSelected ? "取消全选" : "全选"}</button>
      <button type="button" disabled={disabled} onClick={() => props.onBatchFavorite(!props.allFavorited)}>
        <Star size={16} fill={props.allFavorited ? "currentColor" : "none"} />
        {props.allFavorited ? "取消收藏" : "收藏"}
      </button>
      <CategoryPickerPopover mode="batch" side="top" align="center" disabled={disabled}
        selectedCounts={props.selectedCounts} totalSelectedDocs={props.selectedCount}
        onBatchToggleCategory={props.onBatchToggleCategory}
        trigger={<button type="button" disabled={disabled}><Tags size={16}/>标签</button>} />
      <button type="button" className="ws-danger" disabled={disabled} onClick={props.onBatchDelete}>
        <Trash2 size={16}/>删除
      </button>
    </div>
  );
}
