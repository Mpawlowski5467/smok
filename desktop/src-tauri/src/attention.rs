//! Tells the person that a project waits for their answer while they look elsewhere.

use crate::{activate_workspace, show_current, SharedHost};
use std::collections::HashMap;
use tauri::Manager;

const MAX_REQUESTS: usize = 20;

#[derive(Clone, PartialEq)]
pub struct Request {
    id: String,
    session: String,
    title: String,
    body: String,
    soon: bool,
}

/// The open requests of each project, by the label of its view.
pub type Waiting = HashMap<String, Vec<Request>>;

pub fn requests(value: &serde_json::Value) -> Vec<Request> {
    let text = |row: &serde_json::Value, key: &str, limit: usize| {
        row[key]
            .as_str()
            .filter(|text| !text.is_empty() && text.len() <= limit)
            .map(str::to_owned)
    };
    value["requests"]
        .as_array()
        .into_iter()
        .flatten()
        .take(MAX_REQUESTS)
        .filter_map(|row| {
            Some(Request {
                id: text(row, "id", 200)?,
                session: text(row, "session_id", 200)?,
                title: text(row, "title", 400)?,
                body: text(row, "body", 4000)?,
                soon: row["soon"] == true,
            })
        })
        .collect()
}

/// What is new, or has little time left, and what was answered.
fn changes(before: &[Request], after: &[Request]) -> (Vec<Request>, Vec<String>) {
    let news = after
        .iter()
        .filter(|row| {
            !before
                .iter()
                .any(|old| old.id == row.id && old.soon == row.soon)
        })
        .cloned()
        .collect();
    let answered = before
        .iter()
        .filter(|old| !after.iter().any(|row| row.id == old.id))
        .map(|old| old.id.clone())
        .collect();
    (news, answered)
}

/// Takes over what one project waits for. An empty list also clears a stopped project.
pub fn update(app: &tauri::AppHandle, host: &SharedHost, label: &str, after: Vec<Request>) {
    let (app, host, label) = (app.clone(), host.clone(), label.to_owned());
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        let (news, answered, total) = {
            let mut waiting = host.waiting.lock().unwrap();
            let before = waiting.remove(&label).unwrap_or_default();
            let (news, answered) = changes(&before, &after);
            if !after.is_empty() {
                waiting.insert(label.clone(), after);
            }
            let total: usize = waiting.values().map(Vec::len).sum();
            (news, answered, total)
        };
        native::withdraw(&answered);
        let Some(window) = handle.get_window("main") else {
            return;
        };
        let _ = window.set_badge_count((total > 0).then_some(total as i64));
        if news.is_empty() {
            return;
        }
        let looking = window.is_visible().unwrap_or(false)
            && window.is_focused().unwrap_or(false)
            && host.active.lock().unwrap().as_deref() == Some(&label);
        if looking {
            // The request is on screen, so this is when the system's own question makes sense.
            native::when_allowed(|| {});
            return;
        }
        let _ = window.request_user_attention(Some(tauri::UserAttentionType::Informational));
        for row in news {
            let (host, label) = (host.clone(), label.clone());
            native::when_allowed(move || {
                // The system may have asked the person first, and they may have answered
                // Smok before that.
                let waiting = host.waiting.lock().unwrap();
                if waiting
                    .get(&label)
                    .is_some_and(|rows| rows.iter().any(|open| open.id == row.id))
                {
                    native::show(&row.id, &row.title, &row.body);
                }
            });
        }
    });
}

/// A notification was clicked: show its project, and the task that asked.
fn open(app: &tauri::AppHandle, host: &SharedHost, id: &str) {
    let found = host
        .waiting
        .lock()
        .unwrap()
        .iter()
        .find_map(|(label, rows)| {
            let row = rows.iter().find(|row| row.id == id)?;
            Some((label.clone(), row.session.clone()))
        });
    let workspace = found.as_ref().and_then(|(label, _)| {
        let workspaces = host.workspaces.lock().unwrap();
        workspaces
            .values()
            .find(|item| item.label == *label)
            .cloned()
    });
    let (Some((label, session)), Some(workspace)) = (found, workspace) else {
        // Answered in the meantime.
        show_current(app, host, false);
        return;
    };
    if activate_workspace(app, host, &workspace).is_err() {
        return;
    }
    if let Some(webview) = app.get_webview(&label) {
        let detail = serde_json::json!({ "detail": session });
        let _ = webview.eval(format!(
            "window.dispatchEvent(new CustomEvent('smok:open-task', {detail}))"
        ));
    }
}

/// Listens for clicks on notifications. Called once, on the main thread.
pub fn prepare(app: &tauri::AppHandle, host: &SharedHost) {
    let (app, host) = (app.clone(), host.clone());
    native::on_click(move |id| {
        let (handle, host) = (app.clone(), host.clone());
        let _ = app.run_on_main_thread(move || open(&handle, &host, &id));
    });
}

#[cfg(target_os = "macos")]
mod native {
    use block2::{Block, RcBlock};
    use objc2::{
        define_class, msg_send,
        rc::Retained,
        runtime::{AnyClass, AnyObject, Bool, NSObject},
    };
    use objc2_foundation::{NSArray, NSBundle, NSError, NSString};
    use std::sync::OnceLock;

    #[link(name = "UserNotifications", kind = "framework")]
    extern "C" {}

    // UNAuthorizationOptions and UNNotificationPresentationOptions.
    const SOUND: usize = 1 << 1;
    const ALERT: usize = 1 << 2;
    const LIST: usize = 1 << 3;
    const BANNER: usize = 1 << 4;

    static CLICKED: OnceLock<Box<dyn Fn(String) + Send + Sync>> = OnceLock::new();

    define_class!(
        // SAFETY: NSObject has no rules for subclasses, and this one has no state.
        #[unsafe(super(NSObject))]
        #[name = "SmokNotificationDelegate"]
        struct Delegate;

        impl Delegate {
            #[unsafe(method(userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:))]
            fn clicked(&self, _center: &AnyObject, response: &AnyObject, done: &Block<dyn Fn()>) {
                // SAFETY: a UNNotificationResponse has these properties.
                let id: Retained<NSString> = unsafe {
                    let notification: Retained<AnyObject> = msg_send![response, notification];
                    let request: Retained<AnyObject> = msg_send![&notification, request];
                    msg_send![&request, identifier]
                };
                if let Some(clicked) = CLICKED.get() {
                    clicked(id.to_string());
                }
                done.call(());
            }

            // Smok is in front, but with another project.
            #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
            fn present(&self, _center: &AnyObject, _note: &AnyObject, done: &Block<dyn Fn(usize)>) {
                done.call((SOUND | LIST | BANNER,));
            }
        }
    );

    /// None where the system has no such thing, or outside an app bundle, where asking
    /// for it ends the process.
    fn center() -> Option<Retained<AnyObject>> {
        NSBundle::mainBundle().bundleIdentifier()?;
        let class = AnyClass::get(c"UNUserNotificationCenter")?;
        // SAFETY: a class method without arguments that returns the shared object.
        unsafe { msg_send![class, currentNotificationCenter] }
    }

    /// Asks the person the first time, and goes on only once they agree.
    pub fn when_allowed(then: impl Fn() + Send + 'static) {
        let Some(center) = center() else { return };
        let done = RcBlock::new(move |allowed: Bool, error: *mut NSError| {
            // SAFETY: null, or an error that lives as long as this call.
            if let Some(error) = unsafe { error.as_ref() } {
                eprintln!("Notifications: {}", error.localizedDescription());
            }
            if allowed.as_bool() {
                then();
            }
        });
        // SAFETY: the center copies the block.
        unsafe {
            let _: () = msg_send![&center, requestAuthorizationWithOptions: SOUND | ALERT, completionHandler: &*done];
        }
    }

    pub fn show(id: &str, title: &str, body: &str) {
        let (Some(center), Some(content), Some(request), Some(sound)) = (
            center(),
            AnyClass::get(c"UNMutableNotificationContent"),
            AnyClass::get(c"UNNotificationRequest"),
            AnyClass::get(c"UNNotificationSound"),
        ) else {
            return;
        };
        // SAFETY: the documented properties of these classes. A request without a trigger
        // is shown at once, and replaces an earlier one with the same identifier.
        unsafe {
            let content: Retained<AnyObject> = msg_send![content, new];
            let sound: Retained<AnyObject> = msg_send![sound, defaultSound];
            let _: () = msg_send![&content, setTitle: &*NSString::from_str(title)];
            let _: () = msg_send![&content, setBody: &*NSString::from_str(body)];
            let _: () = msg_send![&content, setSound: &*sound];
            let request: Retained<AnyObject> = msg_send![
                request,
                requestWithIdentifier: &*NSString::from_str(id),
                content: &*content,
                trigger: Option::<&AnyObject>::None,
            ];
            let done: Option<&Block<dyn Fn(*mut NSError)>> = None;
            let _: () =
                msg_send![&center, addNotificationRequest: &*request, withCompletionHandler: done];
        }
    }

    pub fn withdraw(ids: &[String]) {
        if ids.is_empty() {
            return;
        }
        let Some(center) = center() else { return };
        let ids: Vec<_> = ids.iter().map(|id| NSString::from_str(id)).collect();
        let ids = NSArray::from_retained_slice(&ids);
        // SAFETY: an array of strings, as the method expects.
        unsafe {
            let _: () = msg_send![&center, removeDeliveredNotificationsWithIdentifiers: &*ids];
        }
    }

    pub fn on_click(clicked: impl Fn(String) + Send + Sync + 'static) {
        let Some(center) = center() else { return };
        if CLICKED.set(Box::new(clicked)).is_err() {
            return;
        }
        // SAFETY: `new` returns an initialised object. The center keeps only a weak
        // reference, so the delegate is never released.
        unsafe {
            let delegate: Retained<Delegate> =
                msg_send![<Delegate as objc2::ClassType>::class(), new];
            let _: () = msg_send![&center, setDelegate: &*delegate];
            std::mem::forget(delegate);
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use std::sync::Mutex;

        // Answers for the three objects that the system nests in a click.
        define_class!(
            // SAFETY: NSObject has no rules for subclasses, and this one has no state.
            #[unsafe(super(NSObject))]
            #[name = "SmokClickedNotification"]
            struct Clicked;

            impl Clicked {
                #[unsafe(method_id(notification))]
                fn notification(&self) -> Retained<AnyObject> {
                    // SAFETY: returns this object itself.
                    unsafe { msg_send![self, self] }
                }
                #[unsafe(method_id(request))]
                fn request(&self) -> Retained<AnyObject> {
                    // SAFETY: returns this object itself.
                    unsafe { msg_send![self, self] }
                }
                #[unsafe(method_id(identifier))]
                fn identifier(&self) -> Retained<NSString> {
                    NSString::from_str("approval-1")
                }
            }
        );

        #[test]
        fn a_click_names_its_request() {
            static NAMED: Mutex<Vec<String>> = Mutex::new(Vec::new());
            assert!(CLICKED
                .set(Box::new(|id| NAMED.lock().unwrap().push(id)))
                .is_ok());
            let done = RcBlock::new(|| NAMED.lock().unwrap().push("done".into()));
            // SAFETY: `new` returns initialised objects, sent as the system sends them.
            unsafe {
                let delegate: Retained<Delegate> =
                    msg_send![<Delegate as objc2::ClassType>::class(), new];
                let clicked: Retained<Clicked> =
                    msg_send![<Clicked as objc2::ClassType>::class(), new];
                let _: () = msg_send![
                    &delegate,
                    userNotificationCenter: &*clicked,
                    didReceiveNotificationResponse: &*clicked,
                    withCompletionHandler: &*done,
                ];
            }
            assert_eq!(*NAMED.lock().unwrap(), ["approval-1", "done"]);
        }
    }
}

/// Elsewhere the taskbar entry asks for attention, and nothing more.
#[cfg(not(target_os = "macos"))]
mod native {
    pub fn when_allowed(_then: impl Fn() + Send + 'static) {}
    pub fn show(_id: &str, _title: &str, _body: &str) {}
    pub fn withdraw(_ids: &[String]) {}
    pub fn on_click(_clicked: impl Fn(String) + Send + Sync + 'static) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(id: &str, soon: bool) -> Request {
        requests(&serde_json::json!({"requests": [
            {"id": id, "session_id": "s", "title": "t", "body": "b", "soon": soon}
        ]}))
        .remove(0)
    }

    #[test]
    fn a_request_is_news_once_and_again_when_little_time_is_left() {
        let (first, soon) = (row("a", false), row("a", true));
        assert_eq!(changes(&[], &[first.clone()]).0.len(), 1);
        assert!(changes(&[first.clone()], &[first.clone()]).0.is_empty());
        let (news, answered) = changes(&[first], &[soon]);
        assert_eq!((news.len(), answered.len()), (1, 0));
    }

    #[test]
    fn an_answered_request_is_withdrawn() {
        let (news, answered) = changes(&[row("a", false), row("b", false)], &[row("b", false)]);
        assert!(news.is_empty());
        assert_eq!(answered, ["a"]);
    }

    #[test]
    fn incomplete_rows_are_left_out() {
        let value = serde_json::json!({"requests": [{"id": "a"}, 3, null]});
        assert!(requests(&value).is_empty());
        assert!(requests(&serde_json::json!({})).is_empty());
    }
}
