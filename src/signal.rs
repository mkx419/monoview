#[derive(Debug, Clone, Copy)]
pub enum UserEvent {
    Interrupt,
}

#[cfg(unix)]
mod imp {
    use super::UserEvent;

    use std::thread::{self, JoinHandle};

    use signal_hook::{consts::SIGINT, iterator::Signals};
    use tao::event_loop::EventLoopProxy;

    pub struct SignalGuard {
        handle: signal_hook::iterator::Handle,
        thread: Option<JoinHandle<()>>,
    }

    impl Drop for SignalGuard {
        fn drop(&mut self) {
            self.handle.close();

            if let Some(thread) = self.thread.take() {
                let _ = thread.join();
            }
        }
    }

    pub fn install(proxy: EventLoopProxy<UserEvent>) -> Option<SignalGuard> {
        let mut signals = Signals::new([SIGINT]).ok()?;
        let handle = signals.handle();

        let thread = thread::spawn(move || {
            if signals.forever().next().is_some() {
                let _ = proxy.send_event(UserEvent::Interrupt);
            }
        });

        Some(SignalGuard {
            handle,
            thread: Some(thread),
        })
    }
}

#[cfg(windows)]
mod imp {
    use super::UserEvent;

    use std::sync::{Mutex, OnceLock};
    use tao::event_loop::EventLoopProxy;
    use windows_sys::Win32::System::Console::{
        CTRL_BREAK_EVENT, CTRL_C_EVENT, SetConsoleCtrlHandler,
    };

    static ACTIVE_PROXY: OnceLock<Mutex<Option<EventLoopProxy<UserEvent>>>> = OnceLock::new();

    unsafe extern "system" fn ctrl_handler(ctrl_type: u32) -> i32 {
        if ctrl_type == CTRL_C_EVENT || ctrl_type == CTRL_BREAK_EVENT {
            let proxy = ACTIVE_PROXY
                .get()
                .and_then(|lock| lock.lock().ok())
                .and_then(|guard| guard.clone());

            if let Some(proxy) = proxy {
                let _ = proxy.send_event(UserEvent::Interrupt);
                return 1;
            }
        }

        0
    }

    pub struct SignalGuard;

    impl Drop for SignalGuard {
        fn drop(&mut self) {
            unsafe {
                SetConsoleCtrlHandler(Some(ctrl_handler), 0);
            }

            if let Some(lock) = ACTIVE_PROXY.get()
                && let Ok(mut guard) = lock.lock()
            {
                *guard = None;
            }
        }
    }

    pub fn install(proxy: EventLoopProxy<UserEvent>) -> Option<SignalGuard> {
        let lock = ACTIVE_PROXY.get_or_init(|| Mutex::new(None));

        if let Ok(mut guard) = lock.lock() {
            *guard = Some(proxy);
        } else {
            return None;
        }

        let ok = unsafe { SetConsoleCtrlHandler(Some(ctrl_handler), 1) };
        if ok != 0 {
            Some(SignalGuard)
        } else {
            if let Ok(mut guard) = lock.lock() {
                *guard = None;
            }
            None
        }
    }
}

pub use imp::install;
