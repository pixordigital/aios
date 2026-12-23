import importlib as _il
for _m in ["aios.tools.calculator","aios.tools.web_search","aios.tools.send_email","aios.tools.send_whatsapp","aios.tools.read_file","aios.tools.current_datetime","aios.tools.http_get","aios.tools.http_request","aios.tools.code","aios.tools.transform","aios.tools.if_branch","aios.tools.wait","aios.tools.hubspot","aios.tools.pipedrive","aios.tools.rdstation","aios.tools.transcribe","aios.tools.voice_call","aios.tools.python_sandbox","aios.tools.sql_query","aios.tools.crm","aios.tools.lead_scoring","aios.tools.leads","aios.tools.hire","aios.tools.dynamic","aios.tools.rag_search","aios.tools.etl_url","aios.tools.meet","aios.tools.calendar","aios.tools.schedule_tasks","aios.tools.schedule_requests","aios.tools.cal_booking","aios.tools.proactive_alerts","aios.tools.load_skills","aios.tools.read_skill","aios.tools.memory","aios.tools.team_collaboration","aios.tools.whatsapp_template","aios.tools.whatsapp_template_studio", "aios.tools.mcp_external","aios.tools.br_enrich","aios.tools.gmail","aios.tools.whatsapp_pending"]:
    try:
        _il.import_module(_m)
    except Exception:
        pass
