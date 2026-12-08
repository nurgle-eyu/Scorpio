import { useCallback, useEffect, useRef, useState } from 'react';
import type { CompanionApiClient } from '../api';
import type { WorkspaceSummary } from '../types';

export interface LoadedWorkspaceDoc {
  workspaceId: string;
  name: string;
  content: string;
  savedContent: string;
}

interface UseWorkspaceDocsOptions {
  api: CompanionApiClient;
  companionId: string;
  active: boolean;
  activeWorkspaceId: string;
  onChangeWorkspaceId: (wsId: string) => void;
  onNotify: (msg: string) => void;
  preferChapterDoc?: boolean;
}

function pickInitialDocName(docs: string[] | undefined, currentName: string, preferChapter: boolean): string {
  const cleanCurrent = currentName.trim();
  if (docs && docs.includes(cleanCurrent)) {
    return cleanCurrent;
  }
  if (preferChapter && docs && docs.length > 0) {
    const draft = docs.find((d) => d !== 'canon_sheet.md');
    if (draft) return draft;
  }
  return docs?.[0] || 'canon_sheet.md';
}

export function useWorkspaceDocs({
  api,
  companionId,
  active,
  activeWorkspaceId,
  onChangeWorkspaceId,
  onNotify,
  preferChapterDoc = false,
}: UseWorkspaceDocsOptions) {
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [wsId, setWsId] = useState(activeWorkspaceId || 'story_01');
  const [docName, setDocName] = useState(preferChapterDoc ? 'ch01_draft.md' : 'canon_sheet.md');
  const [loadedDoc, setLoadedDoc] = useState<LoadedWorkspaceDoc | null>(null);
  const [loadingDoc, setLoadingDoc] = useState(false);
  const [savingDoc, setSavingDoc] = useState(false);

  const docRequest = useRef(0);
  const currentDoc =
    loadedDoc?.workspaceId === wsId && loadedDoc.name === docName.trim() ? loadedDoc : null;

  const loadWorkspaceDoc = useCallback(
    async (workspaceId: string, name: string, emptyContent = '') => {
      const cleanName = name.trim();
      if (!companionId || !workspaceId || !cleanName) return;
      const request = ++docRequest.current;
      setLoadingDoc(true);
      try {
        const content = await api.readWorkspaceDoc(companionId, workspaceId, cleanName);
        if (request === docRequest.current) {
          setLoadedDoc({
            workspaceId,
            name: cleanName,
            content: content || emptyContent,
            savedContent: content,
          });
        }
      } catch (err) {
        if (request === docRequest.current) {
          onNotify(err instanceof Error ? err.message : '读取稿纸失败');
        }
      } finally {
        if (request === docRequest.current) {
          setLoadingDoc(false);
        }
      }
    },
    [api, companionId, onNotify]
  );

  const selectWorkspace = useCallback(
    (workspaceId: string, docs?: string[], emptyContent?: string, forceDocName?: string) => {
      const nextDoc =
        forceDocName?.trim() || pickInitialDocName(docs, docName, preferChapterDoc);
      setWsId(workspaceId);
      setDocName(nextDoc);
      setLoadedDoc(null);
      onChangeWorkspaceId(workspaceId);
      void loadWorkspaceDoc(workspaceId, nextDoc, emptyContent);
    },
    [docName, loadWorkspaceDoc, onChangeWorkspaceId, preferChapterDoc]
  );

  const refreshWorkspaces = useCallback(async () => {
    if (!companionId) return [];
    const list = await api.listWorkspaces(companionId);
    setWorkspaces(list);
    return list;
  }, [api, companionId]);

  useEffect(() => {
    if (!active || !companionId) return;
    const request = ++docRequest.current;
    setLoadedDoc(null);
    api
      .listWorkspaces(companionId)
      .then((list) => {
        if (request !== docRequest.current) return;
        setWorkspaces(list);
        const hasActive = list.some((w) => w.workspace_id === activeWorkspaceId);
        const target = hasActive
          ? activeWorkspaceId
          : list[0]?.workspace_id || activeWorkspaceId || 'story_01';
        const targetDocs = list.find((w) => w.workspace_id === target)?.docs;
        const nextDoc = pickInitialDocName(targetDocs, docName, preferChapterDoc);
        setWsId(target);
        setDocName(nextDoc);
        if (target !== activeWorkspaceId) {
          onChangeWorkspaceId(target);
        }
        void loadWorkspaceDoc(target, nextDoc);
      })
      .catch((err) => {
        if (request === docRequest.current) {
          onNotify(err instanceof Error ? err.message : '读取故事空间失败');
        }
      });
    return () => {
      docRequest.current += 1;
    };
  }, [api, active, companionId]);

  const setDocContent = useCallback((nextContent: string, persisted = false) => {
    setLoadedDoc((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        content: nextContent,
        savedContent: persisted ? nextContent : prev.savedContent,
      };
    });
  }, []);

  const saveWorkspaceDoc = useCallback(
    async (overrideContent?: string, overrideDocName?: string, createOnly = false) => {
      const targetDocName = (overrideDocName || currentDoc?.name || docName).trim();
      const targetWs = currentDoc?.workspaceId || wsId;
      const contentToSave = overrideContent !== undefined ? overrideContent : currentDoc?.content;
      if (!companionId || !targetWs || !targetDocName || contentToSave === undefined) return false;
      setSavingDoc(true);
      try {
        await api.saveWorkspaceDoc(companionId, targetWs, targetDocName, contentToSave, {
          create_only: createOnly,
          expected_content: createOnly ? undefined : currentDoc?.savedContent,
        });
        if (targetDocName === docName.trim() && targetWs === wsId) {
          setLoadedDoc((prev) =>
            prev?.workspaceId === targetWs && prev.name === targetDocName
              ? { ...prev, savedContent: contentToSave }
              : prev
          );
        }
        const list = await api.listWorkspaces(companionId).catch(() => null);
        if (list) setWorkspaces(list);
        return true;
      } catch (err) {
        onNotify(err instanceof Error ? err.message : '保存稿纸失败');
        return false;
      } finally {
        setSavingDoc(false);
      }
    },
    [api, companionId, currentDoc, docName, onNotify, wsId]
  );

  return {
    workspaces,
    wsId,
    docName,
    setDocName,
    loadedDoc,
    currentDoc,
    loadingDoc,
    savingDoc,
    setLoadedDoc,
    setDocContent,
    loadWorkspaceDoc,
    selectWorkspace,
    saveWorkspaceDoc,
    refreshWorkspaces,
  };
}
