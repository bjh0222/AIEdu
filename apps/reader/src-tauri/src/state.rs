use crate::{
    error::{ReaderError, ReaderResult},
    models::StagedImport,
};
use std::{
    collections::HashMap,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
};
use tokio::sync::Mutex as AsyncMutex;

#[derive(Default)]
pub struct AppState {
    imports: Mutex<HashMap<String, StagedImport>>,
    picker_lock: AsyncMutex<()>,
    storage_lock: Mutex<()>,
    screen_awake: AtomicBool,
}

impl AppState {
    pub fn insert_import(&self, staged: StagedImport) -> ReaderResult<()> {
        let mut imports = self
            .imports
            .lock()
            .map_err(|_| ReaderError::Internal("import state lock poisoned".to_string()))?;
        imports.insert(staged.id.clone(), staged);
        Ok(())
    }

    pub fn import(&self, id: &str) -> ReaderResult<StagedImport> {
        let imports = self
            .imports
            .lock()
            .map_err(|_| ReaderError::Internal("import state lock poisoned".to_string()))?;
        imports
            .get(id)
            .cloned()
            .ok_or(ReaderError::StagedImportNotFound)
    }

    pub fn remove_import(&self, id: &str) -> ReaderResult<Option<StagedImport>> {
        let mut imports = self
            .imports
            .lock()
            .map_err(|_| ReaderError::Internal("import state lock poisoned".to_string()))?;
        Ok(imports.remove(id))
    }

    pub fn import_ids(&self) -> ReaderResult<Vec<String>> {
        let imports = self
            .imports
            .lock()
            .map_err(|_| ReaderError::Internal("import state lock poisoned".to_string()))?;
        Ok(imports.keys().cloned().collect())
    }

    pub async fn lock_picker(&self) -> ReaderResult<tokio::sync::MutexGuard<'_, ()>> {
        self.picker_lock
            .try_lock()
            .map_err(|_| ReaderError::Internal("another document picker is already open".to_string()))
    }

    pub fn lock_storage(&self) -> ReaderResult<std::sync::MutexGuard<'_, ()>> {
        self.storage_lock
            .lock()
            .map_err(|_| ReaderError::Internal("storage transaction lock poisoned".to_string()))
    }

    pub fn set_screen_awake_requested(&self, enabled: bool) {
        self.screen_awake.store(enabled, Ordering::SeqCst);
    }

    pub fn screen_awake_requested(&self) -> bool {
        self.screen_awake.load(Ordering::SeqCst)
    }
}
