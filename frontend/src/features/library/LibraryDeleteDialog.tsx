import { useEffect, useId, useRef, useState } from "react";
import type { RefObject } from "react";
import type { LibraryMediaFile } from "../../api/library";
import { storageTypeLabel } from "./display";

/** What a confirmed Delete dialog asks the page to run (PRODUCT_SPEC §21). */
export type LibraryDeleteChoice =
  | { kind: "catalog" }
  | { kind: "file"; copy: LibraryMediaFile };

function copyLabel(copy: LibraryMediaFile) {
  return `${storageTypeLabel(copy.storage_type)} — ${copy.display_path ?? copy.path}`;
}

interface LibraryDeleteDialogProps {
  title: string;
  /** Current physical copies of the item (catalog ids only). */
  copies: LibraryMediaFile[];
  /** Copies that must not be offered as a physical delete target. */
  blockedCopyIds: ReadonlySet<number>;
  /**
   * Retry of a server-confirmed retryable physical failure: the dialog is
   * fixed to this original copy. It offers no other copy and no
   * catalog-only action, and cannot submit when the current copies no
   * longer show that copy.
   */
  fixedCopyId: number | null;
  cancelRef: RefObject<HTMLButtonElement | null>;
  onCancel: () => void;
  onConfirm: (choice: LibraryDeleteChoice) => void;
}

const PHYSICAL_CONSEQUENCE =
  "Permanently deletes the physical file on disk for the selected copy and its catalog record. If this is the last copy when deleted, the Library item will also be removed.";

/**
 * Single item-level Delete dialog (PRODUCT_SPEC §21). A fresh open starts
 * with `Also delete files` OFF (catalog-only removal); turning it on
 * requires exactly one physical copy. Only a sole copy is chosen
 * automatically; several copies never have a default. Turning the option
 * off clears the choice. A retry open is fixed to its original copy.
 * Confirm never falls back from one operation to the other.
 */
export function LibraryDeleteDialog({
  title,
  copies,
  blockedCopyIds,
  fixedCopyId,
  cancelRef,
  onCancel,
  onConfirm,
}: LibraryDeleteDialogProps) {
  const id = useId();
  const [alsoDeleteFiles, setAlsoDeleteFiles] = useState(false);
  const [selectedCopyId, setSelectedCopyId] = useState<number | null>(null);

  // Escape cancels wherever focus is while the dialog is open (a click on
  // a disabled control can move focus out of the dialog).
  const cancelHandler = useRef(onCancel);
  useEffect(() => { cancelHandler.current = onCancel; });
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      cancelHandler.current();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  const buttons = (canConfirm: boolean, confirm: () => void) => (
    <>
      <button ref={cancelRef} type="button" className="button-secondary" onClick={onCancel}>
        Cancel
      </button>
      <button type="button" className="button-danger" disabled={!canConfirm} onClick={confirm}>
        Confirm Delete
      </button>
    </>
  );

  if (fixedCopyId != null) {
    // Only the original copy as shown by the current copies; never a stale
    // snapshot of it.
    const fixed = copies.find((copy) => copy.id === fixedCopyId) ?? null;
    const available = fixed != null && !blockedCopyIds.has(fixed.id);
    return (
      <section
        role="dialog"
        className="library-detail-body"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-consequence`}
      >
        <h3 id={`${id}-title`}>Retry Delete File for “{title}”</h3>
        {available ? (
          <>
            <p>This retry deletes only the copy from the failed attempt:</p>
            <p className="library-path">{copyLabel(fixed)}</p>
            <p id={`${id}-consequence`}>{PHYSICAL_CONSEQUENCE}</p>
            {copies.length > 1 && <p>Other copies are not deleted and stay in the Library.</p>}
          </>
        ) : (
          <p id={`${id}-consequence`} className="muted-note">
            The copy from the failed attempt is not shown in the current Library details, so it cannot be deleted from here.
          </p>
        )}
        {buttons(available, () => {
          if (available) onConfirm({ kind: "file", copy: { ...fixed } });
        })}
      </section>
    );
  }

  const eligible = copies.filter((copy) => !blockedCopyIds.has(copy.id));
  const physicalAvailable = eligible.length > 0;
  // A choice that is no longer a current eligible copy is no choice.
  const selected = alsoDeleteFiles
    ? eligible.find((copy) => copy.id === selectedCopyId) ?? null
    : null;
  const canConfirm = !alsoDeleteFiles || selected != null;

  const toggle = (checked: boolean) => {
    setAlsoDeleteFiles(checked);
    setSelectedCopyId(
      checked && copies.length === 1 && eligible.length === 1 ? eligible[0].id : null,
    );
  };

  const confirm = () => {
    if (!alsoDeleteFiles) onConfirm({ kind: "catalog" });
    else if (selected) onConfirm({ kind: "file", copy: { ...selected } });
  };

  let consequence = "Removes only this Library entry. The file on disk is not deleted.";
  if (alsoDeleteFiles) {
    consequence = selected ? PHYSICAL_CONSEQUENCE : "Choose the one physical copy to delete.";
  }

  return (
    <section
      role="dialog"
      className="library-detail-body"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-consequence`}
    >
      <h3 id={`${id}-title`}>Delete “{title}”</h3>
      <div>
        <label>
          <input
            type="checkbox"
            checked={alsoDeleteFiles}
            // Never lock a checked box: the user must always be able to
            // turn the physical option back off.
            disabled={!physicalAvailable && !alsoDeleteFiles}
            onChange={(event) => toggle(event.currentTarget.checked)}
          />{" "}
          Also delete files
        </label>
      </div>
      {!physicalAvailable && (
        <p className="muted-note">
          {copies.length === 0
            ? "No physical copies are recorded for this item."
            : "No physical copy can be deleted here: an earlier Delete File attempt for it was refused or its result is unknown."}
        </p>
      )}
      {alsoDeleteFiles && physicalAvailable && (
        <fieldset>
          <legend>Physical copy to delete</legend>
          {copies.map((copy) => (
            <div key={copy.id}>
              <label className="library-path">
                <input
                  type="radio"
                  name={`${id}-copy`}
                  value={copy.id}
                  checked={selected?.id === copy.id}
                  disabled={blockedCopyIds.has(copy.id)}
                  onChange={() => setSelectedCopyId(copy.id)}
                />{" "}
                {copyLabel(copy)}
                {blockedCopyIds.has(copy.id) && " (cannot be deleted here)"}
              </label>
            </div>
          ))}
        </fieldset>
      )}
      <p id={`${id}-consequence`}>{consequence}</p>
      {alsoDeleteFiles && copies.length > 1 && (
        <p>Other copies are not deleted and stay in the Library.</p>
      )}
      {buttons(canConfirm, confirm)}
    </section>
  );
}
