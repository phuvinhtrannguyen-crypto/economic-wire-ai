import { createClient } from 'npm:@supabase/supabase-js@2';

const corsHeaders: Record<string, string> = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, x-client-info, apikey, content-type',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
};

function jsonResponse(body: Record<string, unknown>, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...corsHeaders, 'Content-Type': 'application/json' },
  });
}

Deno.serve(async (req: Request) => {
  if (req.method === 'OPTIONS') {
    return new Response('ok', { headers: corsHeaders });
  }
  if (req.method !== 'POST') {
    return jsonResponse({ error: 'Phương thức không được hỗ trợ' }, 405);
  }

  const supabaseUrl = Deno.env.get('SUPABASE_URL') ?? '';
  const serviceRoleKey = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? '';
  if (!supabaseUrl || !serviceRoleKey) {
    return jsonResponse({ error: 'Thiếu cấu hình server Supabase' }, 500);
  }

  const authHeader = req.headers.get('Authorization') ?? '';
  const token = authHeader.replace(/^Bearer\s+/i, '').trim();
  if (!token) {
    return jsonResponse({ error: 'Thiếu token xác thực' }, 401);
  }

  const supabaseAdmin = createClient(supabaseUrl, serviceRoleKey, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const { data: callerData, error: callerErr } = await supabaseAdmin.auth.getUser(token);
  if (callerErr || !callerData?.user) {
    return jsonResponse({ error: 'Phiên đăng nhập không hợp lệ' }, 401);
  }
  const caller = callerData.user;

  const { data: adminRow, error: adminErr } = await supabaseAdmin
    .from('admin_users')
    .select('role, is_active')
    .eq('user_id', caller.id)
    .maybeSingle();

  if (adminErr || !adminRow || !adminRow.is_active || adminRow.role !== 'super_admin') {
    return jsonResponse({ error: 'Chỉ super_admin mới có quyền tạo tài khoản mới' }, 403);
  }

  let payload: { email?: unknown; password?: unknown; role?: unknown };
  try {
    payload = await req.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON không hợp lệ' }, 400);
  }

  const email = typeof payload.email === 'string' ? payload.email.trim().toLowerCase() : '';
  const password = typeof payload.password === 'string' ? payload.password : '';
  const role = typeof payload.role === 'string' ? payload.role : 'none';

  if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return jsonResponse({ error: 'Email không hợp lệ' }, 400);
  }
  if (password.length < 8) {
    return jsonResponse({ error: 'Mật khẩu tối thiểu 8 ký tự' }, 400);
  }
  if (!['none', 'admin', 'super_admin'].includes(role)) {
    return jsonResponse({ error: 'Vai trò không hợp lệ' }, 400);
  }

  const { data: created, error: createErr } = await supabaseAdmin.auth.admin.createUser({
    email,
    password,
    email_confirm: true,
  });

  if (createErr || !created?.user) {
    return jsonResponse(
      { error: createErr?.message || 'Không thể tạo tài khoản Auth mới' },
      400,
    );
  }

  if (role === 'admin' || role === 'super_admin') {
    const { error: grantErr } = await supabaseAdmin.from('admin_users').upsert(
      {
        user_id: created.user.id,
        email,
        role,
        is_active: true,
        created_by: caller.id,
      },
      { onConflict: 'user_id' },
    );
    if (grantErr) {
      return jsonResponse({ error: grantErr.message }, 500);
    }
  }

  await supabaseAdmin.from('audit_logs').insert({
    actor_id: caller.id,
    actor_type: 'admin',
    action: 'create_user',
    entity_type: 'auth_user',
    entity_id: created.user.id,
    details: { email, initial_role: role },
  });

  return jsonResponse({
    user_id: created.user.id,
    email,
    role,
  });
});
