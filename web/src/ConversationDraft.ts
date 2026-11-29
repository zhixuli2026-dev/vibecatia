import { Api, ComposerConflictError } from "./api";
import type { DesignDestination } from "./DesignConversation";
import type { DraftPin, RepairReport, RepairSource } from "./ConversationReferences";

export type RepairDraft = {source:RepairSource; report:RepairReport; index:number|null};
export type ComposerContent = {
  schema:1; prompt:string; pins:DraftPin[]; loose?:DraftPin; focus?:DesignDestination & {revision:number};
  editTarget:string; saveWhenValid:boolean; page:number; repair:RepairDraft|null; stale:DraftPin|null;
};
type Stored = {version:string|null; content:ComposerContent|null};
type Journal = {project:string|null; provisional:boolean; base:string|null; content:ComposerContent|null;
  write?:{version:string;content:ComposerContent|null}; sending?:{id:string; signature:string}};
const prefix="vibecatia-composer/";
function sorted(_:string,value:unknown){
  if(value && typeof value==="object" && !Array.isArray(value)) return Object.fromEntries(Object.entries(value).sort(([a],[b])=>a<b?-1:a>b?1:0));
  return value;
}
const same=(a:unknown,b:unknown)=>JSON.stringify(a,sorted)===JSON.stringify(b,sorted);
const message=(error:unknown)=>error instanceof Error?error.message:String(error);

export function clearComposerJournals() {
  for(const key of Object.keys(sessionStorage)) if(key.startsWith(prefix)) sessionStorage.removeItem(key);
}

export class ConversationDraft {
  readonly key:string;
  project:string|null;
  initialized=false;
  dirty=false;
  status="";
  error="";
  conflict:Stored|null=null;
  content:ComposerContent|null=null;
  sending?:Journal["sending"];
  private version:string|null=null;
  private write?:Journal["write"];
  private created:boolean;
  private journal:boolean;
  private creating?:Promise<void>;
  private saving?:Promise<void>;
  private timer?:ReturnType<typeof setTimeout>;
  private notify=()=>{};
  private disabled=false;
  constructor(private api:Api, readonly id:string, existing:boolean, project:string|null) {
    this.key=prefix+id;
    const raw=sessionStorage.getItem(this.key);
    let local:Journal|undefined;
    try {local=raw?JSON.parse(raw):undefined;} catch {sessionStorage.removeItem(this.key);}
    this.journal=!!local;
    this.created=existing && !local?.provisional;
    this.project=local?.project??project;
    this.version=local?.base??null;
    this.content=local?.content??null;
    this.write=local?.write;
    this.sending=local?.sending;
    this.dirty=!!local;
    this.initialized=!existing && !local;
  }
  listen(callback:()=>void) {this.notify=callback;}
  dispose() {clearTimeout(this.timer);this.notify=()=>{};this.disabled=true;}
  private path() {return "/design/threads/"+this.id+"/draft";}
  ensure(project=this.project):Promise<void> {
    if(this.created) return Promise.resolve();
    this.project=project;
    if(!this.creating) this.creating=this.api.json("/design/threads",{id:this.id,project_id:project}).then(()=>{
      this.created=true;
      if(this.journal) this.persist();
    }).finally(()=>{this.creating=undefined;});
    return this.creating;
  }
  private persist(){
    if(this.disabled)return;
    if(!this.dirty && !this.sending && !this.write){
      sessionStorage.removeItem(this.key); this.journal=false;return;
    }
    try {
      sessionStorage.setItem(this.key,JSON.stringify({project:this.project,provisional:!this.created,base:this.version,
        content:this.content,write:this.write,sending:this.sending} satisfies Journal));
      this.journal=true;
    } catch {this.error="浏览器暂存空间不足，请等候服务器保存草稿。";}
  }
  private accept(remote:Stored){
    this.version=remote.version;this.content=remote.content;this.dirty=false;
    this.write=undefined;this.conflict=null;this.sending=undefined;
    this.status=remote.content?"草稿已同步":"";this.error="";this.persist();
  }
  async load():Promise<ComposerContent|null>{
    await this.ensure();
    const remote=await this.api.json<Stored>(this.path());
    if(this.sending){
      const accepted=remote.version===this.sending.id || (await this.api.json<{turns:{id:string}[]}>("/design/threads/"+this.id)).turns.some(t=>t.id===this.sending?.id);
      if(accepted){this.accept(remote);this.initialized=true;return this.content;}
    }
    if(this.write && remote.version===this.write.version){this.version=remote.version;this.write=undefined;}
    if(!this.journal || same(this.content,remote.content)){
      const sending=this.sending;
      this.accept(remote);
      this.sending=sending;
    }
    else if(this.version!==remote.version){this.conflict=remote;this.status="草稿存在其他版本";}
    else {this.status="草稿待同步";this.write=undefined;}
    this.initialized=true;this.persist();this.notify();
    return this.content;
  }
  change(content:ComposerContent|null, project:string|null) {
    if(!this.initialized || this.disabled || same(content,this.content))return;
    this.project=project;
    this.content=content;this.dirty=true;this.error="";this.status="草稿待同步";this.persist();this.notify();
    this.schedule();
  }
  schedule() {
    clearTimeout(this.timer);
    if(this.dirty && !this.conflict && !this.disabled) this.timer=setTimeout(()=>void this.flush().catch(()=>{}),450);
  }
  async flush():Promise<string|null>{
    clearTimeout(this.timer);
    if(!this.initialized)throw new Error("正在恢复对话草稿。");
    if(this.conflict)throw new ComposerConflictError("请先处理另一窗口的草稿。");
    if(!this.saving && this.dirty) this.saving=this.drain().finally(()=>{this.saving=undefined;});
    if(this.saving)await this.saving;
    return this.version;
  }
  private async drain(){
    try {
      await this.ensure();
      while(this.dirty && !this.disabled){
        const write=this.write??{version:crypto.randomUUID(),content:this.content};
        this.write=write;this.persist();
        await this.api.json(this.path(),{base_version:this.version,version:write.version,content:write.content});
        this.version=write.version;this.write=undefined;this.dirty=!same(this.content,write.content);this.persist();
      }
      this.status=this.content?"草稿已同步":"";this.error="";
    } catch(error){
      if(error instanceof ComposerConflictError){
        const remote=await this.api.json<Stored>(this.path());
        if(this.write?.version===remote.version){this.version=remote.version;this.write=undefined;}
        else this.conflict=remote;
      }
      this.error=message(error);this.status="草稿待同步";this.persist();throw error;
    } finally {this.notify();}
  }
  async checkConflict(){
    this.conflict=await this.api.json<Stored>(this.path());
    this.status="草稿存在其他版本";this.persist();this.notify();
  }
  async resolve(keepMine:boolean){
    const remote=await this.api.json<Stored>(this.path());
    if(!this.conflict || remote.version!==this.conflict.version){
      this.conflict=remote;this.notify();throw new Error("另一窗口刚更新了草稿，请核对最新内容。");
    }
    if(keepMine){
      this.version=remote.version;this.write=undefined;this.sending=undefined;this.conflict=null;this.dirty=true;this.persist();
      await this.flush();
    } else this.accept(remote);
    this.notify();return this.content;
  }
  markSending(id:string,signature:string){this.sending={id,signature};this.persist();}
  accepted(turnId:string){this.accept({version:turnId,content:null});this.notify();}
}
