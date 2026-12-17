import {createHash} from 'node:crypto';
import {existsSync,mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {getDataPaths} from '../paths.mjs';
const _paths=getDataPaths();
export const EVIDENCE_DIR=_paths.evidenceDir;
export function saveEvidence(receipt,dir=EVIDENCE_DIR){
 const text=JSON.stringify(receipt),id=createHash('sha256').update(text).digest('hex');mkdirSync(dir,{recursive:true});
 try{writeFileSync(join(dir,id+'.json'),text,{flag:'wx',mode:0o600});}catch(e){if(e.code!=='EEXIST')throw e;}
 return id;
}
export function readEvidence(id,dir=EVIDENCE_DIR){
 if(!/^[a-f0-9]{64}$/.test(id||''))throw new Error('证据 ID 无效。');
 const local=join(dir,id+'.json');
 const file=existsSync(local)?local:(_paths.legacyEvidenceDir&&existsSync(join(_paths.legacyEvidenceDir,id+'.json'))?join(_paths.legacyEvidenceDir,id+'.json'):local);
 const raw=readFileSync(file,'utf8');
 if(createHash('sha256').update(raw).digest('hex')!==id)throw new Error('证据内容校验失败。');
 return JSON.parse(raw);
}
