import { useEffect, useRef, useState } from "react";
import { useIsMutating, useMutation, useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";
import {
  LIBRARY_PAGE_SIZE,
  deleteLibraryFile,
  getLibraryItem,
  removeLibraryItem,
  useLibraryItem,
  useLibraryList,
} from "../api/library";
import type {
  LibraryItem,
  LibraryListResult,
  LibraryMediaFile,
} from "../api/library";
import { ApiRequestError } from "../api/client";
import { storageTypeLabel } from "../features/library/display";
import { LibraryDetail } from "../features/library/LibraryDetail";
import { LibraryDeleteDialog } from "../features/library/LibraryDeleteDialog";
import type { LibraryDeleteChoice } from "../features/library/LibraryDeleteDialog";
import { LibraryTable } from "../features/library/LibraryTable";

/** Mutation input: the catalog id to delete plus the title for messages. */
interface RemoveVariables {
  itemId: string;
  title: string;
}

interface DeleteVariables extends RemoveVariables {
  copy: LibraryMediaFile;
}

/**
 * Read-only reconciliation input: after a successful delete (`checkOnly`
 * false) or as the safe follow-up to an unknown delete result (true).
 */
interface RefreshVariables extends DeleteVariables {
  checkOnly: boolean;
}

/** One open Delete dialog; `key` makes every open start fresh. */
interface DeleteDialogState extends RemoveVariables {
  key: number;
  /** Copies seen when the dialog opened; live detail data wins. */
  copies: LibraryMediaFile[];
  /** Retry of a server-confirmed retryable failure: its original copy. */
  fixedCopyId: number | null;
}

const libraryOperationKey = ["library", "operation"];

/**
 * Exact Delete File outcomes (backend `_DELETE_ERROR_BODIES`, ARCHITECTURE
 * §38) that guarantee no file and no catalog change. Only these may offer a
 * destructive retry; any other or unknown code is never retried, even when
 * flagged retryable.
 */
const SAFE_RETRY_OUTCOMES = new Map<string, number>([
  ["media_file_target_changed", 409],
  ["storage_delete_failed", 500],
  ["database_busy", 503],
  ["library_database_failed", 500],
]);

/** Exact refusals that also guarantee nothing changed (not retryable). */
const KNOWN_REFUSALS = new Map<string, number>([
  ["media_file_shared_path", 409],
  ["media_file_reference_unverifiable", 409],
  ["media_file_missing", 409],
  ["media_file_invalid_target", 409],
  ["media_file_not_found", 404],
  ["library_item_not_found", 404],
]);

function isSafeRetry(error: unknown) {
  return error instanceof ApiRequestError && error.retryable && SAFE_RETRY_OUTCOMES.get(error.code) === error.status;
}

/**
 * Anything that is neither a safe retry nor a known refusal — a network
 * rejection, an untyped or unknown response, or a catalog commit failure
 * after the unlink — may already have deleted the file.
 */
function isUnknownOutcome(error: unknown) {
  if (isSafeRetry(error)) return false;
  return !(error instanceof ApiRequestError && !error.retryable && KNOWN_REFUSALS.get(error.code) === error.status);
}

/**
 * Physical delete targets (item + copy id) whose result is unknown. Kept in
 * memory for the QueryClient's lifetime — independent of the page, the last
 * mutation, the selection and route remounts — so they are never
 * re-dispatched. A later read that still lists the copy does not clear it:
 * the file may already be gone. Nothing is persisted.
 */
const unresolvedDeleteTargets = new WeakMap<QueryClient, Set<string>>();

function unresolvedTargets(client: QueryClient) {
  let targets = unresolvedDeleteTargets.get(client);
  if (!targets) {
    targets = new Set();
    unresolvedDeleteTargets.set(client, targets);
  }
  return targets;
}

function targetKey(itemId: string, copyId: number) {
  return JSON.stringify([itemId, copyId]);
}

/**
 * The original copy of a fixed physical retry, only from a settled
 * successful read of exactly that item (`status` success and `fetchStatus`
 * idle). TanStack keeps old data after a failed refetch, so retained data
 * in an error, pending or fetching state is never used.
 */
function freshFixedCopy(
  state: { status: string; fetchStatus: string; data: LibraryItem | undefined } | undefined,
  itemId: string,
  copyId: number,
): LibraryMediaFile | null {
  if (!state || state.status !== "success" || state.fetchStatus !== "idle" || state.data?.id !== itemId) return null;
  return state.data.media_files.find((copy) => copy.id === copyId) ?? null;
}

function copyLabel(copy: LibraryMediaFile) {
  return `${storageTypeLabel(copy.storage_type)} — ${copy.display_path ?? copy.path}`;
}

function deletedFileMessage(target: DeleteVariables) {
  return `Deleted file for “${target.title}”: ${copyLabel(target.copy)}.`;
}

function checkedStateMessage(target: DeleteVariables, item: LibraryItem | null) {
  if (!item) return `“${target.title}” is no longer present in the Library.`;
  if (item.media_files.some((copy) => copy.id === target.copy.id)) {
    return `“${target.title}” still lists ${copyLabel(target.copy)}. It stays blocked from Delete File here because the file may already be gone.`;
  }
  return `“${target.title}” no longer lists ${copyLabel(target.copy)}.`;
}

/**
 * Library page (PRODUCT_SPEC §20–21, ARCHITECTURE §37): newest-first
 * paginated catalog list plus a detail panel for the selected item. The
 * API order is the display order; no client-side re-sorting. The detail's
 * single Delete entry opens one dialog: by default it removes only the
 * catalog entry; with `Also delete files` it deletes exactly one chosen
 * physical copy. The two operations never chain or fall back.
 */
export function LibraryPage() {
  const [offset, setOffset] = useState(0);
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  // A fresh object per removal so the focus effect below runs for every
  // success, even when two removed items share a title.
  const [removedNotice, setRemovedNotice] = useState<{ title: string } | null>(
    null,
  );
  const listQuery = useLibraryList(offset);
  const detailQuery = useLibraryItem(selectedItemId);
  const queryClient = useQueryClient();
  const sharedPending = useIsMutating({ mutationKey: libraryOperationKey });
  // Read the cache synchronously too: render notifications can lag behind a
  // second click or a newly mounted observer. Each QueryClient is isolated.
  const operationPending = () => queryClient.isMutating({ mutationKey: libraryOperationKey }) > 0;
  const mutationLock = useRef(false);
  const [deleteDialog, setDeleteDialog] = useState<DeleteDialogState | null>(null);
  const dialogOpenCount = useRef(0);
  const [deletedNotice, setDeletedNotice] = useState<string | null>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const deleteStatusRef = useRef<HTMLDivElement>(null);
  const deleteTrigger = useRef<HTMLButtonElement | null>(null);
  const restoreDeleteFocus = useRef(false);
  const focusTriggerOnRemoveError = useRef(false);
  const pageHeadingRef = useRef<HTMLHeadingElement>(null);
  const shouldFocusPageHeading = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  // Separate GET state: a failed reconciliation must never turn a committed
  // DELETE into a retryable destructive failure. Selection stays locked until
  // this read settles. Query-owned reads prevent cancelled/older responses
  // from overwriting a newer read, independently of the page's lifetime.
  // Keep cache work in the mutation's main callbacks: per-call callbacks
  // depend on a subscribed observer and are not guaranteed after unmount.
  const refreshMutation = useMutation({
    mutationKey: libraryOperationKey,
    mutationFn: async (target: RefreshVariables) => {
      const queryKey = ["library", "detail", target.itemId];
      const previous = queryClient.getQueryData<LibraryItem>(queryKey);
      try {
        const fetched = await queryClient.fetchQuery({
          queryKey, queryFn: () => getLibraryItem(target.itemId), staleTime: 0, retry: false,
        });
        // fetchQuery's raw result may differ from the structurally shared
        // cached value. Query state identity is the generation guard.
        return { item: queryClient.getQueryData<LibraryItem>(queryKey) ?? fetched, state: queryClient.getQueryState(queryKey) };
      } catch (error) {
        if (error instanceof ApiRequestError && error.status === 404) {
          return { item: null, state: queryClient.getQueryState(queryKey) };
        }
        // Keep the already cleaned detail usable on read failure, without
        // restoring it over a newer read. Only the refresh is retryable.
        if (previous && queryClient.getQueryState(queryKey)?.error === error) {
          queryClient.setQueryData(queryKey, previous);
        }
        throw error;
      }
    },
    retry: false,
    onSuccess: async ({ item, state }, target) => {
      const queryKey = ["library", "detail", target.itemId];
      if (!state || queryClient.getQueryState(queryKey) !== state) return;
      // Detail is already reconciled by fetchQuery. Cancel only stale lists,
      // not a newer detail read that may have superseded this operation.
      await queryClient.cancelQueries({ queryKey: ["library", "list"] });
      if (queryClient.getQueryState(queryKey) !== state) return;
      queryClient.setQueriesData<LibraryListResult>(
        { queryKey: ["library", "list"] },
        (previous) => previous ? {
          ...previous,
          items: previous.items.flatMap((cached) => cached.id !== target.itemId ? [cached] : item ? [item] : []),
        } : previous,
      );
      if (!item) {
        if (mounted.current) setSelectedItemId((selected) => selected === target.itemId ? null : selected);
        queryClient.removeQueries({ queryKey: ["library", "detail", target.itemId], exact: true });
      }
      if (!mounted.current) return;
      setDeletedNotice(target.checkOnly
        ? checkedStateMessage(target, item)
        : `${deletedFileMessage(target)} ${item ? item.media_files.length ? "Other copies remain in the Library." : "The Library item has no physical copies recorded." : "The Library item is no longer present."}`);
    },
    onSettled: (_data, error) => {
      mutationLock.current = false;
      void queryClient.invalidateQueries({ queryKey: ["library", "list"], refetchType: error ? "none" : "active" });
    },
  });

  const deleteMutation = useMutation({
    mutationKey: libraryOperationKey,
    mutationFn: (target: DeleteVariables) => {
      // Marked unresolved before dispatch; only a definite outcome clears it.
      unresolvedTargets(queryClient).add(targetKey(target.itemId, target.copy.id));
      return deleteLibraryFile(target.itemId, target.copy.id);
    },
    retry: false,
    onError: (error, target) => {
      if (!isUnknownOutcome(error)) unresolvedTargets(queryClient).delete(targetKey(target.itemId, target.copy.id));
    },
    onSuccess: async (_result, target) => {
      unresolvedTargets(queryClient).delete(targetKey(target.itemId, target.copy.id));
      // Cancel pre-delete reads before updating every cached page: a late
      // background response must not resurrect the deleted copy.
      await queryClient.cancelQueries({ queryKey: ["library"] });
      queryClient.setQueriesData<LibraryListResult>(
        { queryKey: ["library", "list"] },
        (previous) => previous ? {
          ...previous,
          items: previous.items.flatMap((item) => {
            if (item.id !== target.itemId) return [item];
            return [{
              ...item,
              media_files: item.media_files.filter((copy) => copy.id !== target.copy.id),
            }];
          }),
        } : previous,
      );
      queryClient.setQueryData<LibraryItem>(
        ["library", "detail", target.itemId],
        (previous) => previous ? {
          ...previous,
          media_files: previous.media_files.filter((copy) => copy.id !== target.copy.id),
        } : previous,
      );
      if (mounted.current) setDeletedNotice(deletedFileMessage(target));
      // mutateAsync rejects on GET failure, not on DELETE failure. Its own
      // error state offers a read-only retry; absorb rejection here.
      await refreshMutation.mutateAsync({ ...target, checkOnly: false }).catch(() => undefined);
    },
    onSettled: () => { mutationLock.current = false; },
  });

  useEffect(() => {
    if (deleteDialog) cancelRef.current?.focus();
    else if (restoreDeleteFocus.current) {
      restoreDeleteFocus.current = false;
      deleteTrigger.current?.focus();
    }
  }, [deleteDialog]);
  useEffect(() => {
    if (deleteMutation.isPending || deleteMutation.isError) deleteStatusRef.current?.focus();
    if (deletedNotice) pageHeadingRef.current?.focus();
  }, [deleteMutation.isPending, deleteMutation.isError, deletedNotice]);

  const removeMutation = useMutation({
    mutationKey: libraryOperationKey,
    mutationFn: ({ itemId }: RemoveVariables) => removeLibraryItem(itemId),
    onSuccess: (_result, variables) => {
      // Drop the removed item's cached detail so a later re-selection can
      // never resurrect it from the cache...
      queryClient.removeQueries({
        queryKey: ["library", "detail", variables.itemId],
      });
      // ...take it out of the visible page immediately...
      queryClient.setQueryData<LibraryListResult>(
        ["library", "list", { limit: LIBRARY_PAGE_SIZE, offset }],
        (previous) =>
          previous
            ? {
                ...previous,
                items: previous.items.filter(
                  (item) => item.id !== variables.itemId,
                ),
              }
            : previous,
      );
      // ...then re-sync the active list queries with the server's current
      // state (removed items must not linger after a refetch either).
      void queryClient.invalidateQueries({ queryKey: ["library", "list"] });
      if (mounted.current) {
        setSelectedItemId((selected) => selected === variables.itemId ? null : selected);
        setRemovedNotice({ title: variables.title });
      }
    },
    onSettled: () => { mutationLock.current = false; },
  });

  // A failed catalog-only removal confirmed from the dialog returns focus
  // to the (re-enabled) Delete entry next to its error and Retry.
  useEffect(() => {
    if (!removeMutation.isError || !focusTriggerOnRemoveError.current) return;
    focusTriggerOnRemoveError.current = false;
    deleteTrigger.current?.focus();
  }, [removeMutation.isError]);

  const pageNumber = offset / LIBRARY_PAGE_SIZE + 1;

  // Confirmation and either destructive request lock the selection context.
  // While a request is in flight the whole selection context is
  // locked: item selection and page transitions sit disabled (and their
  // handlers are guarded), so the request always settles against the same
  // selected item and page it started with — a reset cannot cancel an
  // in-flight request, so the context must simply not change under it.
  const isRemoving = sharedPending > 0 || removeMutation.isPending || deleteMutation.isPending || refreshMutation.isPending || deleteDialog != null;

  // While any page request is in flight the pagination controls sit in a
  // safe state (disabled), so rapid repeated clicks can never advance the
  // offset more than one page per transition. The query reflects the new
  // key's pending state in the render the click commits.
  const isChangingPage = listQuery.isPending || listQuery.isFetching;

  // When a user-initiated page transition settles (loaded or failed), move
  // keyboard focus to the page status heading: the pagination shell stays
  // mounted, but the clicked control is disabled while fetching, which
  // would otherwise drop focus to <body>. The ref keeps the effect one-shot
  // so later background refetches do not steal focus back.
  useEffect(() => {
    if (!shouldFocusPageHeading.current) {
      return;
    }
    if (listQuery.isPending || listQuery.isFetching) {
      return;
    }
    shouldFocusPageHeading.current = false;
    pageHeadingRef.current?.focus();
  }, [listQuery.isPending, listQuery.isFetching]);

  // A successful removal unmounts the detail panel and its Remove button,
  // which would drop keyboard focus to <body>. Move it to the page status
  // heading instead — a stable target right above the confirmation message.
  useEffect(() => {
    if (removedNotice == null) {
      return;
    }
    pageHeadingRef.current?.focus();
  }, [removedNotice]);

  const goToOffset = (nextOffset: number) => {
    if (operationPending() || mutationLock.current || isRemoving || isChangingPage) {
      return;
    }
    shouldFocusPageHeading.current = true;
    // A page change hides the previous page's rows, so a selection that is
    // no longer visible (and its detail) is cleared instead of lingering.
    setSelectedItemId(null);
    setRemovedNotice(null);
    setDeletedNotice(null);
    deleteMutation.reset();
    refreshMutation.reset();
    setOffset(nextOffset);
  };

  // Retrying a failed page reload is a page transition too: while a retry
  // is already in flight further clicks are ignored (the button is also
  // disabled), and the settled result moves focus to the page heading.
  const handleListRetry = () => {
    if (operationPending() || mutationLock.current || isRemoving || listQuery.isFetching) {
      return;
    }
    shouldFocusPageHeading.current = true;
    void listQuery.refetch();
  };

  // A pending removal locks the selection context entirely (see the
  // isRemoving guards), so a different item can only be selected once the
  // mutation has settled. At that point closing the notice and resetting
  // the settled mutation is safe: no in-flight request remains, so one
  // item's removal outcome can never leak onto another item's detail.
  const handleSelectItem = (itemId: string) => {
    if (operationPending() || mutationLock.current || isRemoving) {
      return;
    }
    if (itemId !== selectedItemId) {
      setRemovedNotice(null);
      removeMutation.reset();
      deleteMutation.reset();
      refreshMutation.reset();
      setDeletedNotice(null);
    }
    setSelectedItemId(itemId);
  };

  // Catalog-only retry is non-destructive: it re-runs the last removal with
  // its original variables directly; the guard only fires when there is
  // nothing to retry.
  const handleRemoveRetry = () => {
    if (!operationPending() && !mutationLock.current && !isRemoving && removeMutation.variables != null) {
      mutationLock.current = true;
      removeMutation.mutate(removeMutation.variables);
    }
  };

  // Classification of the last physical failure. Only an exact
  // server-confirmed no-change outcome offers a destructive retry; an
  // unknown result is guarded for the client's lifetime (see
  // unresolvedDeleteTargets); a known refusal is not offered again while
  // its error is shown.
  const deleteTarget = deleteMutation.variables;
  const unresolved = unresolvedTargets(queryClient);
  const isUnresolved = (itemId: string, copyId: number) => unresolved.has(targetKey(itemId, copyId));
  const deleteOutcomeUnknown = deleteMutation.isError && isUnknownOutcome(deleteMutation.error);
  const physicalRetryable = deleteMutation.isError && isSafeRetry(deleteMutation.error) &&
    deleteTarget != null && !isUnresolved(deleteTarget.itemId, deleteTarget.copy.id);
  const refusedCopy = deleteMutation.isError && !isSafeRetry(deleteMutation.error) ? deleteTarget ?? null : null;
  const isBlockedTarget = (itemId: string, copyId: number) =>
    isUnresolved(itemId, copyId) || (refusedCopy?.itemId === itemId && refusedCopy.copy.id === copyId);

  const openDeleteDialog = (target: RemoveVariables, copies: LibraryMediaFile[], fixedCopyId: number | null) => {
    dialogOpenCount.current += 1;
    setDeleteDialog({ ...target, key: dialogOpenCount.current, copies, fixedCopyId });
  };

  // Opening (and cancelling) changes no other state: an earlier notice or
  // an unresolved read-only refresh and its Retry stay as they were.
  const handleOpenDelete = (item: LibraryItem, trigger: HTMLButtonElement) => {
    if (operationPending() || mutationLock.current || isRemoving || item.id !== selectedItemId) return;
    deleteTrigger.current = trigger;
    openDeleteDialog({ itemId: item.id, title: item.title }, item.media_files.map((copy) => ({ ...copy })), null);
  };

  // Retry of a server-confirmed retryable failure opens a confirmation
  // fixed to the original item/copy; it still needs a fresh confirmation.
  const handleDeleteRetry = (trigger: HTMLButtonElement) => {
    if (operationPending() || mutationLock.current || isRemoving || !deleteTarget || !physicalRetryable ||
        deleteTarget.itemId !== selectedItemId) return;
    deleteTrigger.current = trigger;
    openDeleteDialog({ itemId: deleteTarget.itemId, title: deleteTarget.title }, [], deleteTarget.copy.id);
  };

  // Read-only follow-up to an unknown result: one GET of the item, never a
  // DELETE. Its answer never unblocks the target.
  const handleDeleteCheck = () => {
    if (operationPending() || mutationLock.current || isRemoving || !deleteTarget || !deleteOutcomeUnknown) return;
    mutationLock.current = true;
    setDeletedNotice(null);
    void refreshMutation.mutateAsync({ ...deleteTarget, checkOnly: true }).catch(() => undefined);
  };

  const cancelDelete = () => {
    if (mutationLock.current) return;
    restoreDeleteFocus.current = true;
    setDeleteDialog(null);
  };

  // Exactly one request per confirmation: catalog-only removal or the one
  // chosen copy's Delete File, never both and never a fallback. A blocked
  // physical target, or a retry choice other than its fixed copy, sends
  // nothing.
  const confirmDelete = (choice: LibraryDeleteChoice) => {
    if (operationPending() || mutationLock.current || !deleteDialog || deleteDialog.itemId !== selectedItemId) return;
    if (choice.kind === "catalog" && deleteDialog.fixedCopyId != null) return;
    if (choice.kind === "file" && (isBlockedTarget(deleteDialog.itemId, choice.copy.id) ||
        (deleteDialog.fixedCopyId != null && choice.copy.id !== deleteDialog.fixedCopyId))) return;
    // A fixed retry re-reads the detail query state at click time (the
    // rendered observer state may lag): only a settled successful read of
    // this item that still lists the original copy may dispatch.
    let fixedCopy: LibraryMediaFile | null = null;
    if (deleteDialog.fixedCopyId != null) {
      fixedCopy = freshFixedCopy(queryClient.getQueryState<LibraryItem>(["library", "detail", deleteDialog.itemId]), deleteDialog.itemId, deleteDialog.fixedCopyId);
      if (!fixedCopy || choice.kind !== "file") return;
    }
    mutationLock.current = true;
    const target = { itemId: deleteDialog.itemId, title: deleteDialog.title };
    setDeleteDialog(null);
    setRemovedNotice(null);
    setDeletedNotice(null);
    if (choice.kind === "catalog") {
      deleteMutation.reset();
      focusTriggerOnRemoveError.current = true;
      removeMutation.mutate(target);
    } else {
      removeMutation.reset();
      deleteMutation.mutate({ ...target, copy: fixedCopy ? { ...fixedCopy } : choice.copy });
    }
  };

  // Live detail data wins over the open-time snapshot. A fixed retry uses
  // only a settled successful detail read: data retained after a failed
  // (for example 404) or still-running refetch is not fresh, and a copy the
  // detail no longer shows is never added back.
  let dialogCopies: LibraryMediaFile[] = [];
  let dialogBlocked = new Set<number>();
  if (deleteDialog) {
    if (deleteDialog.fixedCopyId != null) {
      const fixed = freshFixedCopy(
        { status: detailQuery.status, fetchStatus: detailQuery.fetchStatus, data: detailQuery.data },
        deleteDialog.itemId,
        deleteDialog.fixedCopyId,
      );
      dialogCopies = fixed ? detailQuery.data?.media_files ?? [] : [];
    } else {
      dialogCopies = detailQuery.data?.id === deleteDialog.itemId ? detailQuery.data.media_files : deleteDialog.copies;
    }
    const dialogItemId = deleteDialog.itemId;
    dialogBlocked = new Set(dialogCopies.filter((copy) => isBlockedTarget(dialogItemId, copy.id)).map((copy) => copy.id));
  }

  const items = listQuery.data?.items ?? [];
  // The pagination shell never unmounts once the user is paging: on any
  // offset > 0 page (loading, error or empty) Previous stays reachable so
  // the user can never get stranded past page 1.
  const showPagination =
    offset > 0 || (listQuery.isSuccess && items.length > 0);

  let pageHeadingText = `Page ${pageNumber}`;
  if (listQuery.isPending) {
    pageHeadingText = `Loading page ${pageNumber}`;
  } else if (listQuery.isError) {
    pageHeadingText = `Page ${pageNumber} failed to load`;
  }

  return (
    <section>
      <h1>Library</h1>
      <h2 ref={pageHeadingRef} className="library-page-heading" tabIndex={-1}>
        {pageHeadingText}
      </h2>
      {deletedNotice && <p className="muted-note" role="status">{deletedNotice}</p>}
      {sharedPending > 0 && !deleteMutation.isPending && !refreshMutation.isPending && !removeMutation.isPending && <p role="status">A Library operation is in progress…</p>}
      {refreshMutation.isPending && <p role="status">Refreshing Library state…</p>}
      {refreshMutation.isError && (
        <div className="error-banner" role="alert">
          <p>{refreshMutation.variables?.checkOnly
            ? "The current Library state could not be checked."
            : "The file was deleted, but the current Library state could not be verified."} {refreshMutation.error.message}</p>
          <button type="button" className="button-secondary" disabled={isRemoving} onClick={() => {
            if (operationPending() || mutationLock.current || isRemoving || !refreshMutation.variables) return;
            mutationLock.current = true;
            void refreshMutation.mutateAsync(refreshMutation.variables).catch(() => undefined);
          }}>Retry Library refresh</button>
        </div>
      )}
      {deleteDialog && (
        <LibraryDeleteDialog
          key={deleteDialog.key}
          title={deleteDialog.title}
          copies={dialogCopies}
          blockedCopyIds={dialogBlocked}
          fixedCopyId={deleteDialog.fixedCopyId}
          cancelRef={cancelRef}
          onCancel={cancelDelete}
          onConfirm={confirmDelete}
        />
      )}
      {((deleteMutation.isPending && !deletedNotice) || deleteMutation.isError) && (
        <div ref={deleteStatusRef} tabIndex={-1} className={deleteMutation.isError ? "error-banner" : "muted-note"}
          role={deleteMutation.isError ? "alert" : "status"}>
          {deleteMutation.isPending ? "Deleting selected file…" : <>
            <p>Could not complete Delete File: {deleteMutation.error?.message}</p>
            {deleteOutcomeUnknown && <>
              <p>{deleteMutation.error instanceof ApiRequestError && deleteMutation.error.code === "media_file_catalog_commit_failed"
                ? "The physical file was deleted, but the catalog is out of sync. The displayed catalog has not been changed."
                : "The result is unknown: the file may already have been deleted."}</p>
              <p>This copy will not be deleted again from here. You can check the current Library state instead; that only reads it.</p>
              <button type="button" className="button-secondary" disabled={isRemoving}
                onClick={handleDeleteCheck}>Check Library state</button>
            </>}
            {physicalRetryable &&
              <button type="button" className="button-secondary" disabled={isRemoving}
                onClick={(event) => handleDeleteRetry(event.currentTarget)}>Retry Delete File</button>}
          </>}
        </div>
      )}
      {removedNotice != null && (
        <p className="muted-note" role="status">
          Removed “{removedNotice.title}” from the Library. The file on disk
          was not deleted.
        </p>
      )}
      {listQuery.isPending ? (
        <p className="placeholder" role="status">
          Loading library…
        </p>
      ) : listQuery.isError ? (
        <div className="error-banner" role="alert">
          <p>
            {listQuery.error instanceof Error
              ? listQuery.error.message
              : "Could not load the Library."}
          </p>
          <button
            type="button"
            className="button-secondary"
            disabled={listQuery.isFetching || isRemoving}
            onClick={handleListRetry}
          >
            Retry
          </button>
        </div>
      ) : items.length === 0 ? (
        <p className="placeholder">
          {offset === 0
            ? "No downloads in the Library yet."
            : "No downloads on this page."}
        </p>
      ) : (
        <div className="library-panel">
          <LibraryTable
            items={items}
            selectedItemId={selectedItemId}
            selectionDisabled={isRemoving}
            onSelect={handleSelectItem}
          />
        </div>
      )}
      {showPagination && (
        <nav className="library-pagination" aria-label="Library pagination">
          <button
            type="button"
            className="button-secondary"
            disabled={offset === 0 || isChangingPage || isRemoving}
            onClick={() =>
              goToOffset(Math.max(0, offset - LIBRARY_PAGE_SIZE))
            }
          >
            Previous
          </button>
          <button
            type="button"
            className="button-secondary"
            disabled={
              !listQuery.data?.has_more || isChangingPage || isRemoving
            }
            onClick={() => goToOffset(offset + LIBRARY_PAGE_SIZE)}
          >
            Next
          </button>
        </nav>
      )}
      {selectedItemId != null && (
        <LibraryDetail
          query={detailQuery}
          deleteAction={{
            disabled: isRemoving,
            removePending: removeMutation.isPending,
            removeError: removeMutation.error,
            onOpen: handleOpenDelete,
            onRemoveRetry: handleRemoveRetry,
          }}
        />
      )}
    </section>
  );
}
