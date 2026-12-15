import { button, dialogShell, element as el, field, icon } from './ui.js';
import { decorateProject, groupLabel } from './projects.js';
import { EFFORT_LABELS, filterModelGroups, modelGroups } from './models.js';
import { attachDictation, micButton, promptAttachments } from './task-inputs.js';

export const PRIORITY_LABELS = { low: 'Niedrig', normal: 'Normal', high: 'Hoch' };
export const WORKSPACE_LABELS = { root: 'Im Projekt', worktree: 'Worktree' };
export const ACCESS_LABELS = { auto: 'Auto', approval: 'Mit Freigaben', full: 'Voll' };

/** Restore only task options. Keep missing T3 assignments visible for explicit replacement. */
export function newTaskDefaults(saved, models, t3) {
  const known = id => (t3 && typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)) || models.some(m => m.id === id);
  const option = (labels, id, fallback) => typeof id === 'string' && Object.hasOwn(labels, id) ? id : fallback;
  return {
    workspace: option(WORKSPACE_LABELS, saved.workspace, 'root'),
    priority: option(PRIORITY_LABELS, saved.priority, 'normal'),
    access: option(ACCESS_LABELS, saved.access, 'full'),
    ponytail: saved.ponytail === true,
    model: known(saved.model) ? saved.model :
      (models.find(m => !m.isHidden && m.isDefault) || models.find(m => !m.isHidden))?.id,
    reviewer: ['none', 'auto'].includes(saved.reviewer) || known(saved.reviewer) ? saved.reviewer : 'auto',
  };
}

/** Whitelist submitted options before storing them, including the unresolved automatic review choice. */
export function taskPreferences({ model, effort, workspace, priority, access, ponytail, reviewer }) {
  return { model, effort, workspace, priority, access, ponytail, reviewer };
}

/** A catalog refresh can change the displayed default without editing the saved draft. */
function displayedEffort(model, effort) {
  return model.efforts.includes(effort) ? effort : model.effort;
}
/** An unchanged draft may retain a temporarily unavailable model. */
function needsWorkModel(task, values, start) {
  return start || !task || values.model !== task.model || values.effort !== task.effort;
}
/** Omit unchanged assignments on draft saves. Return null if a new choice or start is unavailable. */
export function modelFields(task, values, modelOf, start = false) {
  const { model, effort, reviewer } = values;
  const work = needsWorkModel(task, values, start);
  const review = start || !task || reviewer !== task.reviewer;
  const choice = work && modelOf(model);
  if (work && !choice) return null;
  if (review && !['auto', 'none'].includes(reviewer) && !modelOf(reviewer, task?.reviewer)) return null;
  return { ...(work ? { model, effort: displayedEffort(choice, effort) } : {}), ...(review ? { reviewer } : {}) };
}

/**
 * Build the project picker from the current catalog and task creation history.
 * @param {{id: string}[]} projects Selectable projects.
 * @param {{project: string, createdAt: number}[]} tasks Task history including archived cards.
 * @param {number} [limit=5] Number of distinct recent projects to suggest.
 * @returns {{recent: string[], all: string[]}} Recent IDs and the complete alphabetical list.
 */
export function projectChoices(projects, tasks, limit = 5) {
  const known = new Set(projects.map(p => p.id)), recent = [];
  for (const task of [...tasks].sort((a, b) => b.createdAt - a.createdAt)) {
    if (known.has(task.project) && !recent.includes(task.project)) recent.push(task.project);
    if (recent.length === limit) break;
  }
  return { recent, all: [...projects].sort((a, b) => a.id.localeCompare(b.id)).map(p => p.id) };
}

/** The guided task is an editable draft. It must never inherit a full-access preset. */
export function firstTask({ id: project, head }) {
  const prompt = project === 'client_01/project_a' || project === 'Kunde #1/Projekt A'
    ? 'Lies nur die Datei wrap.py. Wie bricht wrap den Text „Grüne Äpfel am See“ bei einer Breite von 12 Zeichen um? Gib die beiden Zeilen aus. Ändere keine Dateien.'
    : 'Beschreibe kurz den Aufbau dieses Projekts und den Zweck der wichtigsten Dateien. Ändere keine Dateien.';
  return { project, prompt, workspace: head ? 'worktree' : 'root', access: 'approval', reviewer: 'none' };
}

function defaults() {
  try { return JSON.parse(localStorage.getItem('hub-task-defaults') || '{}') || {}; } catch { return {}; }
}
function saveDefaults(values) {
  try { localStorage.setItem('hub-task-defaults', JSON.stringify(values)); } catch { /* Session only. */ }
}

/**
 * Open one draft and return a callback to refresh its model choices while it is open.
 * Read the latest catalog on refresh without overwriting unsaved editor values.
 */
export function openTaskForm({ projects, getData, projectOf, projectTitle, projectNameFor, groupOf,
  providerLabel, act }, task, preset, guided) {
  const data = getData();

  function segmented(options, value, onChange) {
    const group = el('div', 'tb-seg'); group.setAttribute('role', 'group');
    for (const [id, label] of options) {
      const option = el('button', '', label); option.type = 'button'; option.dataset.value = id;
      option.setAttribute('aria-pressed', String(id === value));
      option.addEventListener('click', () => {
        for (const other of group.children) other.setAttribute('aria-pressed', String(other === option));
        onChange(id);
      });
      group.append(option);
    }
    return group;
  }

  const { dialog, head, titleBox } = dialogShell('task-form', task ? 'Aufgabe #' + task.id + ' bearbeiten' : 'Neue Aufgabe');
  if (!data.t3) titleBox.append(el('p', 'tb-sub', 'Simulation ohne Modellaufruf.'));
  const saved = defaults();
  let models = data.models;
  const values = task ? { ...task } : {
    ...newTaskDefaults(saved, models, data.t3),
    title: '', prompt: '', project: preset && projectOf(preset) ? preset : '',
  };
  if (!task && guided && values.project) Object.assign(values, firstTask(projectOf(preset)));
  const initialModel = models.find(m => m.id === values.model);
  if (!task && saved.reviewer !== 'auto' && values.reviewer === 'auto' && initialModel?.autoReviewer === undefined &&
      !data.autoReviewers?.[initialModel?.provider]) values.reviewer = 'none';
  const modelOf = (id, assigned = task?.model) => models.find(m => m.id === id && (!m.isHidden || id === assigned));
  if (!task) values.effort = modelOf(values.model)?.efforts.includes(saved.effort) && saved.model === values.model ? saved.effort : modelOf(values.model)?.effort;
  const form = el('form', 'tb-form'); form.noValidate = true;
  const error = el('p', 'tb-error'); error.id = 'task-form-error'; error.setAttribute('role', 'alert');
  /** Place feedback next to the focused field even when the footer is far below it. */
  function showError(control, message) {
    const field = control.closest('.tb-field');
    field.querySelector('.tb-label, .tb-label-row').after(error);
    error.textContent = message;
    control.setAttribute('aria-invalid', 'true');
    control.setAttribute('aria-describedby', error.id);
    control.focus();
    error.scrollIntoView({ block: 'nearest' });
  }
  function clearError(target) {
    const control = form.querySelector('[aria-invalid="true"]');
    if (!control || (target && target !== control)) return;
    control.removeAttribute('aria-invalid');
    control.removeAttribute('aria-describedby');
    error.remove();
  }
  const titleInput = el('input'); titleInput.value = values.title; titleInput.maxLength = 200;
  titleInput.placeholder = 'Optional – sonst aus dem Aufgabentext';
  const choices = projectChoices(projects, data.recentProjects ?? data.tasks);
  const projectPicker = el('details', 'tb-project-picker');
  const projectSelect = el('summary', 'tb-project-trigger');
  projectSelect.value = values.project || '';
  const selectionLabel = () => {
    projectSelect.textContent = projectSelect.value ? projectTitle(projectSelect.value) : 'Projekt wählen …';
    if (projectSelect.value) decorateProject(projectSelect, projectOf(projectSelect.value));
  };
  selectionLabel();
  projectSelect.setAttribute('aria-label', 'Projekt auswählen');
  const projectPanel = el('div', 'tb-project-panel');
  const projectSearch = el('input'); projectSearch.type = 'search';
  projectSearch.placeholder = 'Projekt oder Ordner suchen …';
  projectSearch.setAttribute('aria-label', 'Projekte durchsuchen');
  const projectResults = el('div', 'tb-project-results');
  const projectStatus = el('p', 'tb-field-hint'); projectStatus.setAttribute('role', 'status');
  const renderProjects = () => {
    projectResults.replaceChildren();
    const words = projectSearch.value.toLocaleLowerCase('de').trim().split(/\s+/).filter(Boolean);
    const matches = words.length ? choices.all.filter(id => {
      const haystack = (projectNameFor(id) + ' ' + id).toLocaleLowerCase('de');
      return words.every(word => haystack.includes(word));
    }) : choices.all;
    const addChoice = id => {
      const option = button('', 'tb-project-option', () => {
        projectSelect.value = id; clearError(projectSelect); selectionLabel(); projectPicker.open = false; projectSelect.focus();
      });
      option.setAttribute('aria-pressed', String(id === projectSelect.value));
      const name = el('span', '', projectTitle(id));
      decorateProject(name, projectOf(id));
      option.append(name, el('small', '', id));
      projectResults.append(option);
    };
    const matchSet = words.length ? new Set(matches) : null;
    const recent = words.length ? [] : choices.recent.filter(id => !matchSet || matchSet.has(id));
    const recentSet = new Set(recent);
    if (recent.length) {
      projectResults.append(el('div', 'tb-project-group', 'Zuletzt genutzt'));
      recent.forEach(addChoice);
    }
    let lastGroup = null;
    for (const id of matches) {
      if (recentSet.has(id)) continue;
      const group = groupOf(id);
      if (group !== lastGroup) {
        projectResults.append(el('div', 'tb-project-group', groupLabel(group))); lastGroup = group;
      }
      addChoice(id);
    }
    projectStatus.textContent = matches.length ? matches.length + (matches.length === 1 ? ' Projekt' : ' Projekte') : 'Keine passenden Projekte';
  };
  projectSearch.addEventListener('input', renderProjects);
  function bindPicker(picker, trigger, search, results, render) {
    picker.setAttribute('name', 'task-choice');
    picker.addEventListener('toggle', () => {
      if (!picker.open) return;
      search.value = '';
      render();
      results.scrollTop = 0;
      search.focus();
      if (picker.classList.contains('tb-model-picker')) results.parentElement.scrollIntoView?.({ block: 'nearest' });
    });
    picker.addEventListener('keydown', event => {
      if (!picker.open || event.isComposing) return;
      if (event.key === 'Escape') {
        event.preventDefault(); event.stopPropagation(); picker.open = false; trigger.focus();
      } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const options = [...results.querySelectorAll('button')];
        const index = options.indexOf(document.activeElement);
        const next = event.key === 'ArrowDown' ? Math.min(index + 1, options.length - 1) : index - 1;
        event.preventDefault();
        if (next < 0) search.focus(); else options[next]?.focus();
      } else if (event.key === 'Enter' && event.target === search) {
        event.preventDefault(); results.querySelector('button')?.click();
      }
    });
    picker.addEventListener('focusout', event => {
      if (event.relatedTarget && !picker.contains(event.relatedTarget)) picker.open = false;
    });
  }
  form.addEventListener('pointerdown', event => {
    for (const open of form.querySelectorAll('.tb-project-picker[open]')) {
      if (!open.contains(event.target)) open.open = false;
    }
  });
  bindPicker(projectPicker, projectSelect, projectSearch, projectResults, renderProjects);
  projectPanel.append(projectSearch, projectResults, projectStatus);
  projectPicker.append(projectSelect, projectPanel);

  function modelPicker(label, isReview, onSelect) {
    const picker = el('details', 'tb-project-picker tb-model-picker' + (isReview ? ' tb-review-picker' : ''));
    const trigger = el('summary', 'tb-project-trigger');
    const panel = el('div', 'tb-project-panel');
    const search = el('input'); search.type = 'search'; search.autocomplete = 'off';
    search.placeholder = 'Modell oder Anbieter suchen …';
    search.setAttribute('aria-label', isReview ? 'Review-Modelle durchsuchen' : 'Modelle durchsuchen');
    const results = el('div', 'tb-project-results');
    const status = el('span', 'tb-field-hint'); status.setAttribute('role', 'status');
    let groups, selected;
    const render = () => {
      results.replaceChildren();
      let found = 0;
      for (const group of filterModelGroups(groups, search.value)) {
        results.append(el('div', 'tb-project-group', group.label));
        for (const [id, text] of group.options) {
          const option = button(text, 'tb-project-option', () => {
            picker.open = false;
            clearError(trigger);
            onSelect(id);
            trigger.focus();
          });
          option.setAttribute('aria-pressed', String(id === selected));
          results.append(option);
          found++;
        }
      }
      status.textContent = found ? '' : 'Keine passenden Einträge';
      status.hidden = !!found;
    };
    const refresh = () => {
      selected = isReview ? values.reviewer || 'auto' : values.model;
      groups = modelGroups(models, providerLabel, isReview ? { model: values.model, autoReviewers: getData().autoReviewers } : null,
        isReview ? task?.reviewer : task?.model);
      const match = groups.flatMap(group => group.options).find(([id]) => id === selected);
      trigger.textContent = match?.[1] || (isReview ? 'Review-Modell nicht verfügbar' : 'Modell nicht verfügbar');
      trigger.title = trigger.textContent;
      trigger.setAttribute('aria-label', label + ' · ' + trigger.textContent);
      if (picker.open) render();
    };
    search.addEventListener('input', render);
    bindPicker(picker, trigger, search, results, render);
    panel.append(search, results, status);
    picker.append(trigger, panel);
    refresh();
    return { picker, trigger, refresh };
  }
  const modelSelect = modelPicker('Modell', false, id => {
    values.model = id;
    values.effort = modelOf(id)?.effort;
    syncModels();
  });
  const effortSlot = el('div');
  const renderEffort = () => {
    const model = modelOf(values.model);
    if (!model) { effortSlot.replaceChildren(); return; }
    const selected = displayedEffort(model, values.effort);
    const options = model.efforts.map(id => [id, model.effortLabels?.[id] ?? EFFORT_LABELS[id] ?? (id || 'Standard')]);
    // Keep long lists usable on narrow screens.
    let control;
    if (options.length > 5) {
      control = el('select');
      for (const [id, label] of options) control.append(new Option(label, id));
      control.value = selected;
      control.addEventListener('change', () => { values.effort = control.value; });
    } else {
      control = segmented(options, selected, id => { values.effort = id; });
    }
    control.setAttribute('aria-label', 'Stärke (Reasoning)');
    effortSlot.replaceChildren(control);
  };
  renderEffort();
  const reviewerSelect = modelPicker('Review durch', true, id => {
    values.reviewer = id;
    reviewerSelect.refresh();
    reviewHint.hidden = id === 'none';
  });
  const syncModels = () => {
    models = getData().models;
    modelSelect.refresh();
    renderEffort();
    reviewerSelect.refresh();
  };
  const prompt = el('textarea'); prompt.value = values.prompt; prompt.rows = 6; prompt.maxLength = 20000;
  prompt.setAttribute('aria-label', 'Aufgabe für den Agenten');
  prompt.placeholder = 'Ziel, Akzeptanzkriterien und was nicht angefasst werden soll …';
  const mic = micButton(el), micHint = el('p', 'tb-mic-hint');
  const promptLabel = el('div', 'tb-label-row'); promptLabel.append(el('span', 'tb-label', 'Aufgabe für den Agenten'));
  const promptField = el('div', 'tb-field');
  const promptEditor = el('div', 'tb-prompt-editor'); promptEditor.append(prompt, mic);
  const inputs = promptAttachments(prompt, task?.attachments || [], el);
  promptField.append(promptLabel, promptEditor, micHint, inputs.root);
  prompt.addEventListener('input', () => { if (prompt.value.trim()) clearError(prompt); });
  const rowA = el('div', 'tb-row');
  const modelRow = el('div', 'tb-model-row');
  modelRow.append(field('Modell', modelSelect.picker));
  const ponytail = el('input'); ponytail.type = 'checkbox';
  ponytail.checked = values.ponytail === true;
  if (data.t3) {
    const toggle = el('label', 'tb-ponytail');
    toggle.title = 'Ponytail Full für diesen Auftrag verwenden';
    toggle.append(el('span', 'tb-label', 'Ponytail'), ponytail);
    modelRow.append(toggle);
  }
  rowA.append(field('Projekt', projectPicker), modelRow);
  const rowB = el('div', 'tb-row');
  rowB.append(field('Arbeitsplatz', segmented(Object.entries(WORKSPACE_LABELS), values.workspace, id => { values.workspace = id; }), 'Ein Worktree setzt einen ersten Commit voraus.'),
    field('Stärke (Reasoning)', effortSlot));
  const rowC = el('div', 'tb-row');
  rowC.append(field('Priorität', segmented(Object.entries(PRIORITY_LABELS), values.priority, id => { values.priority = id; })),
    field('Zugriff', segmented(Object.entries(ACCESS_LABELS), values.access, id => { values.access = id; })));
  const review = field('Review durch', reviewerSelect.picker, (data.t3 ? 'Ponytail Review' : 'Simuliertes Review') +
    ' · optional, höchstens ' + (data.maxReviews || 2) + ' Runden. Danach prüfst du.');
  const reviewHint = review.querySelector(':scope > .tb-field-hint');
  reviewHint.hidden = values.reviewer === 'none';
  form.append(field('Titel (optional)', titleInput), rowA, promptField, rowB, rowC, review);
  const foot = el('div', 'tb-foot');
  const submit = async start => {
    values.title = titleInput.value; values.prompt = prompt.value; values.project = projectSelect.value;
    clearError();
    if (!values.project) return showError(projectSelect, 'Bitte ein Projekt wählen.');
    if (!values.prompt.trim()) return showError(prompt, 'Bitte einen Aufgabentext eingeben.');
    const assignments = modelFields(task, values, modelOf, start);
    if (!assignments) {
      if (needsWorkModel(task, values, start) && !modelOf(values.model))
        return showError(modelSelect.trigger, 'Modell nicht verfügbar. Bitte ein anderes Modell wählen.');
      return showError(reviewerSelect.trigger, 'Review-Modell nicht verfügbar. Bitte ein anderes Modell wählen oder das Review ausschalten.');
    }
    const fields = { title: values.title, project: values.project, prompt: values.prompt, ...assignments,
      ponytail: ponytail.checked, workspace: values.workspace, access: values.access, priority: values.priority };
    let ok;
    if (task) {
      if (inputs.removed.length) fields.removeAttachments = inputs.removed;
      ok = await act({ action: 'update', id: task.id, draftVersion: task.draftVersion, ...fields, start },
        start ? 'An den Verteiler übergeben' : 'Aufgabe gespeichert', inputs);
    } else ok = await act({ action: 'create', ...fields, start }, start ? 'Aufgabe angelegt und übergeben' : 'Aufgabe abgelegt', inputs);
    if (!ok) return;
    // Existing tasks store the resolved reviewer, not the original automatic choice.
    if (!task) saveDefaults(taskPreferences(fields));
    dialog.close();
  };
  foot.append(button('Abbrechen', 'tb-btn tb-btn-plain', () => dialog.close()));
  if (task) foot.append(button('Archivieren', 'tb-btn tb-btn-plain', async () => {
    if (await act({ action: 'archive', id: task.id }, 'Archiviert')) dialog.close();
  }));
  const save = button(task ? 'Speichern' : 'Nur ablegen', 'tb-btn tb-btn-back', () => submit(false));
  if (!task) {
    const clock = icon('clock', 'tb-save-clock');
    save.prepend(clock);
    save.title = 'Im Eingang ablegen, ohne einen Agenten zu starten';
  }
  const submitActions = el('div', 'tb-submit-actions');
  submitActions.append(button(task ? 'Speichern & starten ↗' : 'Direkt starten ↗', 'launch tb-approve', () => submit(true)), save);
  foot.append(el('span', 'tb-spacer'), submitActions);
  form.addEventListener('submit', event => { event.preventDefault(); void submit(false); });
  dialog.replaceChildren(head, form, foot);
  attachDictation(mic, prompt, micHint);
  dialog.showModal();
  (task ? prompt : titleInput).focus();
  return syncModels;
}
