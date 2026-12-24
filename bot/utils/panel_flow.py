"""DM-only button panels and scoped input sessions."""
from types import SimpleNamespace
from time import monotonic
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from bot.utils.ui_helper import smart_render,edit_tracked_panel

def keyboard(rows,back=None):
    items=[[B(label,callback_data=action) for label,action in row] for row in rows]
    if back: items.append([B("Kembali",callback_data=back)])
    return K(items)

def valid_panel(query,context):
    msg=query.message
    return bool(msg and msg.chat.type=="private" and
        context.user_data.get("ui_panel_chat_id")==msg.chat_id and
        context.user_data.get("ui_panel_msg_id")==msg.message_id)

def begin(context,key,kind,query):
    context.user_data.pop("mem_awaiting" if key=="admin_awaiting" else "admin_awaiting",None)
    context.user_data[key]={"kind":kind,"chat":query.message.chat_id,"expires":monotonic()+300}

def flow_valid(context,key,chat_id):
    flow=context.user_data.get(key)
    if not isinstance(flow,dict) or flow.get("chat")!=chat_id or flow.get("expires",0)<monotonic():
        context.user_data.pop(key,None)
        return None
    return flow

async def call_handler(handler,update,context,args=()):
    """Reuse legacy handler with a private reply collector, never forge actor identity."""
    messages=[]
    original=update.callback_query.message if getattr(update,"callback_query",None) else update.message
    async def reply_text(text,**kwargs):
        messages.append(text)
    async def noop_delete():
        return None
    msg=SimpleNamespace(text=" ".join(["/menu",*args]),reply_to_message=None,reply_text=reply_text,
        chat_id=original.chat_id,message_id=original.message_id,delete=noop_delete)
    proxy=SimpleNamespace(message=msg,effective_user=update.effective_user,effective_chat=update.effective_chat,get_bot=lambda:context.bot)
    old=context.args
    context.args=list(args)
    try:
        await handler(proxy,context)
    finally:
        context.args=old
    return "\n\n".join(messages) or "Selesai."
