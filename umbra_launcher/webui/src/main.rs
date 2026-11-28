#![cfg_attr(target_os="windows", windows_subsystem="windows")]
use std::{io::{BufRead,BufReader,Write,Read},path::PathBuf,process::{Command,Stdio},sync::atomic::{AtomicBool,Ordering}};
use tauri::{Emitter,Manager};
use serde_json::{json,Value};
static BUSY:AtomicBool=AtomicBool::new(false);
struct BusyGuard; impl Drop for BusyGuard{fn drop(&mut self){BUSY.store(false,Ordering::SeqCst);}}
fn bridge()->Result<PathBuf,String>{let exe=std::env::current_exe().map_err(|e|e.to_string())?;let cwd=std::env::current_dir().map_err(|e|e.to_string())?;for p in exe.ancestors().chain(cwd.ancestors()){for b in [p.join("rust_bridge.py"),p.join("umbra_launcher/rust_bridge.py")]{if b.is_file(){return Ok(b)}}}Err("Cannot locate rust_bridge.py in the installed repository.".into())}
fn hidden(c:&mut Command){#[cfg(windows)]{use std::os::windows::process::CommandExt;c.creation_flags(0x08000000);}}
#[tauri::command]
async fn run_job(app:tauri::AppHandle,action:String,settings:Value)->Result<(),String>{
 if !["status","launch","inspect","clear","prepare","controls","install","dep-agility","dep-dxc","dep-fsr","dep-vulkan","restore-agility","restore-dxc","restore-fsr","dep-verify"].contains(&action.as_str()){return Err("Invalid operation".into())}
 if BUSY.swap(true,Ordering::SeqCst){return Err("Another operation is running".into())}
 tauri::async_runtime::spawn_blocking(move||->Result<(),String>{let _guard=BusyGuard;let path=bridge()?;let mut c=Command::new("py");c.arg("-3").arg(&path).arg(&action).current_dir(path.parent().ok_or("Invalid bridge path")?).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());hidden(&mut c);let mut child=c.spawn().map_err(|e|e.to_string())?;if let Some(mut input)=child.stdin.take(){if let Err(e)=writeln!(input,"{}",settings){let _=child.kill();let _=child.wait();return Err(e.to_string())}}
 let stderr=child.stderr.take().ok_or("Missing stderr")?;let err=std::thread::spawn(move||{let mut s=String::new();let _=BufReader::new(stderr).read_to_string(&mut s);s});let stdout=child.stdout.take().ok_or("Missing stdout")?;let mut failure=None;for line in BufReader::new(stdout).lines(){if let Ok(line)=line{if let Ok(v)=serde_json::from_str::<Value>(&line){if v["kind"]=="error"{failure=Some(v["args"][0].as_str().unwrap_or("Backend error").to_owned())}let _=app.emit("bridge-event",v);}}}let result=child.wait().map_err(|e|e.to_string())?;let err=err.join().unwrap_or_default();if let Some(f)=failure{return Err(f)}if !result.success(){return Err(if err.trim().is_empty(){format!("Backend exited: {result}")}else{err})}Ok(())}).await.map_err(|e|e.to_string())?
}
#[tauri::command]
async fn browse()->Result<Option<String>,String>{tauri::async_runtime::spawn_blocking(||rfd::FileDialog::new().add_filter("Windows executable",&["exe"]).pick_file().map(|p|p.to_string_lossy().into_owned())).await.map_err(|e|e.to_string())}
#[tauri::command]
fn open_path(path:String)->Result<(),String>{let p=PathBuf::from(path);if !p.exists(){return Err("Path does not exist".into())}Command::new("explorer.exe").arg(p).spawn().map(|_|()).map_err(|e|e.to_string())}
#[tauri::command]
fn window_action(window:tauri::Window,action:String)->Result<(),String>{let result=match action.as_str(){"drag"=>window.start_dragging(),"min"=>window.minimize(),"max"=>if window.is_maximized().map_err(|e|e.to_string())?{window.unmaximize()}else{window.maximize()},"close"=>{if BUSY.load(Ordering::SeqCst){return Err("Wait until the current operation finishes.".into())}window.close()},_=>return Err("Invalid window action".into())};result.map_err(|e|e.to_string())}
#[tauri::command]
async fn update_job(app:tauri::AppHandle,action:String,mut settings:Value)->Result<Value,String>{
 if !["config","save","check","build","install"].contains(&action.as_str()){return Err("Invalid update action".into())}
 if BUSY.swap(true,Ordering::SeqCst){return Err("Another operation is running".into())}
 let install=action=="install";
 let result=tauri::async_runtime::spawn_blocking(move||->Result<Value,String>{
  let _guard=BusyGuard;
  let path=bridge()?.with_file_name("updater.py");
  if !path.is_file(){return Err("Missing updater.py".into())}
  if install {settings["exe"]=json!(std::env::current_exe().map_err(|e|e.to_string())?);settings["pid"]=json!(std::process::id());}
  let mut c=Command::new("py");c.arg("-3").arg(&path).arg(&action).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());hidden(&mut c);
  let mut child=c.spawn().map_err(|e|e.to_string())?;
  if let Some(mut stdin)=child.stdin.take(){if let Err(e)=writeln!(stdin,"{}",settings){let _=child.kill();let _=child.wait();return Err(e.to_string())}}
  let output=child.wait_with_output().map_err(|e|e.to_string())?;
  let v:Value=serde_json::from_slice(&output.stdout).map_err(|e|format!("Updater: {e} {}",String::from_utf8_lossy(&output.stderr)))?;
  if !output.status.success(){return Err(v["error"].as_str().unwrap_or("Update operation failed").into())} Ok(v)
 }).await.map_err(|e|e.to_string())??;
 if install {app.exit(0);} Ok(result)
}
fn main(){tauri::Builder::default().invoke_handler(tauri::generate_handler![run_job,browse,open_path,window_action,update_job]).setup(|app|{if let Some(w)=app.get_webview_window("main"){let _=w.set_icon(tauri::image::Image::new_owned(include_bytes!("../icons/icon.rgba").to_vec(),256,256)); w.on_window_event(|event|{if let tauri::WindowEvent::CloseRequested{api,..}=event{if BUSY.load(Ordering::SeqCst){api.prevent_close();}}});}Ok(())}).run(tauri::generate_context!()).expect("UMBRA could not initialize");}
