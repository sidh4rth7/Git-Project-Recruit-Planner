import { env } from "cloudflare:workers";
import { getChatGPTUser } from "../../chatgpt-auth";
import { seed, perform, view } from "../../../lib/coordinator.mjs";
export const dynamic = "force-dynamic";
const headers = {"Cache-Control":"no-store", "Vary":"Cookie, OAI-Authenticated-User-Id"};
async function readWorkspace(userId: string) {
  if (!env.DB) throw new Error("The hosted database is unavailable.");
  const existing = await env.DB.prepare("SELECT revision,payload FROM recruit_workspaces WHERE user_id=?").bind(userId).first<{revision:number;payload:string}>();
  if(existing) return existing;
  await env.DB.prepare("INSERT INTO recruit_workspaces(user_id,revision,payload,updated_at) VALUES(?,0,?,?) ON CONFLICT(user_id) DO NOTHING").bind(userId,JSON.stringify(seed()),new Date().toISOString()).run();
  return (await env.DB.prepare("SELECT revision,payload FROM recruit_workspaces WHERE user_id=?").bind(userId).first<{revision:number;payload:string}>())!;
}
export async function GET() {
  const user=await getChatGPTUser();
  if(!user) return Response.json({error:"Sign in with ChatGPT to open your private workbench."},{status:401,headers});
  try {const row=await readWorkspace(user.userId);return Response.json({revision:row.revision,user:{name:user.fullName||"Recruiter"},...view(JSON.parse(row.payload))},{headers});}
  catch(error){console.error("Workbench read failed",error instanceof Error?error.message:"unknown");return Response.json({error:"The workspace could not load. Please try again shortly."},{status:503,headers});}
}
export async function POST(request: Request) {
  const user=await getChatGPTUser();
  if(!user)return Response.json({error:"Sign in to continue."},{status:401,headers});
  if(request.headers.get("Origin")!==new URL(request.url).origin)return Response.json({error:"Same-origin recruiter action required."},{status:403,headers});
  if(!request.headers.get("Content-Type")?.startsWith("application/json"))return Response.json({error:"JSON request required."},{status:415,headers});
  try {
    const text=await request.text();if(text.length>20_000)return Response.json({error:"Request too large."},{status:413,headers});
    const body=JSON.parse(text),row=await readWorkspace(user.userId),state=JSON.parse(row.payload);
    if(request.headers.get("X-Recruit-CSRF")!==state.csrf)return Response.json({error:"Refresh before continuing."},{status:403,headers});
    if(body.revision!==row.revision)return Response.json({error:"This workspace changed in another tab. Refresh and review before trying again."},{status:409,headers});
    if(body.action==="reset"&&body.confirmation!=="RESET DEMO")return Response.json({error:"Type RESET DEMO to reset the fictional workspace."},{status:400,headers});
    const result=perform(state,body.action,body,user.userId),payload=JSON.stringify(result.state);
    if(payload.length>1_000_000)throw new Error("Workspace limit reached. Export your activity before resetting.");
    const written=await env.DB!.prepare("UPDATE recruit_workspaces SET payload=?,revision=revision+1,updated_at=? WHERE user_id=? AND revision=?").bind(payload,new Date().toISOString(),user.userId,row.revision).run();
    if(written.meta.changes!==1)return Response.json({error:"Another action completed first. Refresh and review the latest workspace."},{status:409,headers});
    return Response.json({revision:row.revision+1,user:{name:user.fullName||"Recruiter"},...view(result.state),message:result.message},{headers});
  }catch(error){return Response.json({error:error instanceof Error?error.message:"The action failed."},{status:400,headers});}
}
