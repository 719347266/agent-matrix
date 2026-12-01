import { coreActions } from "./core.js";
import { itemsActions } from "./items.js";
import { chatActions } from "./chat.js";
import { memoryActions } from "./memory.js";
import { onboardingActions } from "./onboarding.js";
import { settingsActions } from "./settings.js";
import { accountActions } from "./account.js";
import { detailActions } from "./detail.js";
import { frameActions, startApp } from "./frame.js";

// Keep inline event handlers and native callbacks connected to the same live module state.
for (const actions of [
  accountActions, chatActions, coreActions, detailActions, frameActions, itemsActions,
  memoryActions, onboardingActions, settingsActions,
]) {
  Object.defineProperties(window, Object.getOwnPropertyDescriptors(actions));
}
startApp();
