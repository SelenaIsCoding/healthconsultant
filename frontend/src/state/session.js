export function createSession(api, storage, state) {
  let generation = 0;
  function capture() {
    const started = generation;
    return () => generation === started;
  }
  function clear() {
    generation++;
    api.setToken("");
    for (const [key, field] of Object.entries(state)) {
      if (Array.isArray(field.value)) field.value = [];
      else if (typeof field.value === "boolean") field.value = false;
      else if (["activeConversationId", "messageDraft"].includes(key)) field.value = "";
      else field.value = null;
    }
    storage.removeItem("healthconsultant_user");
    storage.removeItem("healthconsultant_conversation");
  }
  return { capture, clear };
}
