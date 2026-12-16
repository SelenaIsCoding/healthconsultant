import { prepareAttachment } from "./prepareAttachment.js";
import { ref, computed } from "vue";

export function createAttachments(api, capture, setFailure) {
  const files = ref([]);
  const selectedIds = ref([]);
  const previewFile = ref(null);
  const confirming = ref(false);
  const selectedFiles = computed(() => files.value.filter(file =>
    selectedIds.value.includes(file.file_id || file.localId)));

  async function loadFiles() {
    const current = capture();
    const data = await api.listFiles();
    if (!current()) return;
    files.value = [...files.value.filter(f => f.localId && !f.file_id), ...data.files];
  }

  async function uploadFile(source, existing = null) {
    const current = capture();
    if (source.size > 10 * 1024 * 1024) {
      setFailure(new Error(source.name + " 超过 10MB 限制"));
      return;
    }
    const localId = existing?.localId || crypto.randomUUID();
    if (!existing) {
      files.value.unshift({ localId, name: source.name, size_bytes: source.size, _source: source });
      selectedIds.value.push(localId);
    }
    const local = existing || files.value[0];
    Object.assign(local, { status: "uploading", progress: 8 });
    const timer = setInterval(() => { local.progress = Math.min(88, local.progress + 8); }, 180);
    try {
      const prepared = /\.pdf$/i.test(source.name) ? source : await prepareAttachment(source);
      if (!current() || !files.value.includes(local)) return;
      const data = await api.uploadFile(prepared);
      if (!current() || !files.value.includes(local)) return;
      const duplicate = files.value.find(f => f !== local && f.file_id === data.file.file_id);
      if (duplicate) files.value = files.value.filter(f => f !== local);
      const target = duplicate || local;
      Object.assign(target, data.file, { progress: 100, _source: source });
      selectedIds.value = [...new Set(selectedIds.value.map(id => id === localId ? target.file_id : id))];
      if (target.status === "needs_confirmation") openPreview(target);
      if (["failed", "rejected"].includes(target.status)) {
        setFailure(new Error(target.error || "文件处理失败"), () => retryFile(target));
      }
    } catch (err) {
      if (!current()) return;
      Object.assign(local, { status: "failed", error: err.message });
      setFailure(err, () => retryFile(local));
    } finally { clearInterval(timer); }
  }

  async function retryFile(file) {
    if (file._source && ["failed", "rejected"].includes(file.status)) {
      const old = file.file_id;
      file.localId ||= crypto.randomUUID();
      delete file.file_id;
      selectedIds.value = selectedIds.value.map(id => id === old ? file.localId : id);
      return uploadFile(file._source, file);
    }
    const current = capture();
    try {
      const data = await api.getFile(file.file_id);
      if (current()) Object.assign(file, data.file);
    } catch (err) { if (current()) setFailure(err, () => retryFile(file)); }
  }

  function openPreview(file) { previewFile.value = file; }
  function removeSelectedFile(file) {
    selectedIds.value = selectedIds.value.filter(id => id !== (file.file_id || file.localId));
    if (!file.file_id) files.value = files.value.filter(f => f !== file);
  }
  async function confirmPreview(accepted) {
    const file = previewFile.value;
    if (!file || confirming.value) return;
    const current = capture();
    confirming.value = true;
    try {
      const data = await api.confirmFile(file.file_id, accepted);
      if (!current()) return;
      Object.assign(file, data.file);
      if (!accepted) removeSelectedFile(file);
      if (previewFile.value === file) previewFile.value = null;
    } catch (err) {
      if (current()) setFailure(err, () => previewFile.value === file && confirmPreview(accepted));
    } finally { if (current()) confirming.value = false; }
  }
  return { files, selectedIds, selectedFiles, previewFile, confirming, loadFiles,
    uploadFile, retryFile, confirmPreview, openPreview, removeSelectedFile };
}
