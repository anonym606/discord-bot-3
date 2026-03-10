import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import os
import asyncio
from datetime import datetime

# ─────────────────────────────────────────────
#  CONFIG
# ─────────────────────────────────────────────
TOKEN       = os.getenv("DISCORD_TOKEN", "MTQ4MDU1NTE4MzA1MzIwOTczMg.GEfMqr.7GAvrrovunEvObEEYc0vWO4u6YnwwBOpXnpNd8")
PAYPAL_ME   = os.getenv("PAYPAL_ME", "Kira352311")
PAYCONIQ_ID = os.getenv("PAYCONIQ_ID", "")

# ─────────────────────────────────────────────
#  BASE DE DONNÉES
# ─────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT NOT NULL,
            description  TEXT,
            price        REAL NOT NULL,
            stock        INTEGER DEFAULT -1,
            category     TEXT DEFAULT 'Général',
            emoji        TEXT DEFAULT '📦',
            active       INTEGER DEFAULT 1,
            product_code TEXT DEFAULT ''
        )
    """)
    try:
        conn.execute("ALTER TABLE products ADD COLUMN product_code TEXT DEFAULT ''")
        conn.commit()
    except:
        pass
    c.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id     INTEGER,
            buyer_id       TEXT,
            buyer_name     TEXT,
            quantity       INTEGER DEFAULT 1,
            total          REAL,
            status         TEXT DEFAULT 'pending',
            payment_method TEXT,
            paypal_txn_id  TEXT,
            code_sent      INTEGER DEFAULT 0,
            created_at     TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

def get_products():
    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute("SELECT * FROM products WHERE active = 1")
    rows = c.fetchall()
    conn.close()
    return rows

def save_order(product_id, buyer_id, buyer_name, quantity, total, payment_method):
    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute(
        "INSERT INTO orders (product_id, buyer_id, buyer_name, quantity, total, payment_method) VALUES (?,?,?,?,?,?)",
        (product_id, buyer_id, buyer_name, quantity, total, payment_method)
    )
    oid = c.lastrowid
    c.execute("UPDATE products SET stock = stock - ? WHERE id = ? AND stock > 0", (quantity, product_id))
    conn.commit()
    conn.close()
    return oid

def mark_paid_and_get_info(order_id, txn_id=""):
    conn = sqlite3.connect("shop.db")
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("""
        UPDATE orders SET status='completed', paypal_txn_id=?, code_sent=0
        WHERE id=? AND status='pending'
    """, (txn_id, order_id))
    conn.commit()
    c.execute("""
        SELECT o.buyer_id, o.buyer_name, o.total, o.quantity,
               p.name, p.emoji, p.product_code, o.id
        FROM orders o
        JOIN products p ON o.product_id = p.id
        WHERE o.id = ?
    """, (order_id,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None

def mark_code_sent(order_id):
    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute("UPDATE orders SET code_sent=1 WHERE id=?", (order_id,))
    conn.commit()
    conn.close()

# ─────────────────────────────────────────────
#  LIENS DE PAIEMENT
# ─────────────────────────────────────────────
def make_paypal_link(amount: float, item_name: str, order_id: int) -> str:
    # Génère : https://www.paypal.com/paypalme/Kira352311/9.99
    return f"https://www.paypal.com/paypalme/{PAYPAL_ME}/{amount:.2f}"

def make_bancontact_link(amount: float, order_id: int) -> str | None:
    if PAYCONIQ_ID:
        cents = int(amount * 100)
        callback = f"https://VOTRE-DOMAINE.com/webhook/payconiq/{order_id}"
        return (
            f"https://payconiq.com/pay/1/{PAYCONIQ_ID}"
            f"?amount={cents}"
            f"&description=CMD-{order_id}"
            f"&callbackUrl={callback}"
        )
    return None

# ─────────────────────────────────────────────
#  BOT
# ─────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# ─────────────────────────────────────────────
#  ENVOI DU CODE PAR DM
# ─────────────────────────────────────────────
async def send_product_code(order_info: dict):
    try:
        user = await bot.fetch_user(int(order_info["buyer_id"]))
        if not user:
            return False
        code = order_info.get("product_code", "").strip()
        embed = discord.Embed(
            title="✅ Paiement confirmé — Voici votre code !",
            description=(
                f"Merci pour votre achat **{order_info['emoji']} {order_info['name']}** !\n"
                f"Votre paiement de **{order_info['total']:.2f}€** a bien été reçu."
            ),
            color=0x57F287,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="🆔 Commande", value=f"`#CMD-{order_info['id']}`", inline=True)
        embed.add_field(name="💰 Montant",  value=f"{order_info['total']:.2f}€", inline=True)
        if code:
            embed.add_field(name="🔑 Votre code d'activation", value=f"```\n{code}\n```", inline=False)
            embed.set_footer(text="Gardez ce code précieusement ! Ne le partagez pas.")
        else:
            embed.add_field(name="📦 Livraison", value="Un membre de l'équipe va vous contacter très prochainement.", inline=False)
        await user.send(embed=embed)
        mark_code_sent(order_info["id"])
        print(f"✅ Code envoyé à {order_info['buyer_name']} pour #CMD-{order_info['id']}")
        return True
    except discord.Forbidden:
        print(f"❌ DMs désactivés pour {order_info['buyer_id']}")
        return False
    except Exception as e:
        print(f"❌ Erreur envoi DM : {e}")
        return False

bot.send_product_code = send_product_code

# ─────────────────────────────────────────────
#  VIEWS DISCORD
# ─────────────────────────────────────────────

class ConfirmPaymentView(discord.ui.View):
    def __init__(self, order_id: int, buyer: discord.User, paypal_url: str, total: float, product_name: str, product_emoji: str):
        super().__init__(timeout=600)
        self.order_id      = order_id
        self.buyer         = buyer
        self.total         = total
        self.product_name  = product_name
        self.product_emoji = product_emoji
        self.add_item(discord.ui.Button(
            label=f"Payer {total:.2f}€ sur PayPal",
            url=paypal_url,
            style=discord.ButtonStyle.link,
            emoji="💳",
            row=0
        ))

    @discord.ui.button(label="✅ J'ai payé — Envoyer mon code", style=discord.ButtonStyle.success, row=1)
    async def jai_paye(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        order_info = mark_paid_and_get_info(self.order_id)
        if not order_info:
            await interaction.followup.send("⚠️ Commande déjà traitée ou introuvable. Contactez un admin.", ephemeral=True)
            return
        for item in self.children:
            item.disabled = True
        success = await send_product_code(order_info)
        if success:
            embed = discord.Embed(
                title="✅ Merci pour votre achat !",
                description=(
                    f"**{self.product_emoji} {self.product_name}** enregistré.\n"
                    f"Votre code d'activation a été envoyé en **DM** ! 🎉\n\n"
                    f"*Si vous ne le recevez pas, vérifiez vos paramètres de confidentialité.*"
                ),
                color=0x57F287
            )
            embed.add_field(name="🆔 Commande", value=f"`#CMD-{self.order_id}`", inline=True)
            embed.add_field(name="💰 Montant",  value=f"{self.total:.2f}€",      inline=True)
        else:
            embed = discord.Embed(
                title="⚠️ DMs désactivés",
                description=(
                    f"Paiement enregistré (`#CMD-{self.order_id}`), mais vos **DMs sont désactivés**.\n"
                    f"Activez les DMs et contactez un admin avec ce numéro de commande."
                ),
                color=0xFEE75C
            )
        await interaction.edit_original_response(embed=embed, view=self)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.danger, emoji="✖️", row=1)
    async def cancel(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(embed=discord.Embed(description="❌ Commande annulée.", color=0x555555), view=self)


class PaymentView(discord.ui.View):
    def __init__(self, product, quantity: int, buyer: discord.User):
        super().__init__(timeout=120)
        self.product  = product
        self.quantity = quantity
        self.buyer    = buyer
        pid, name, desc, price, stock, cat, emoji, active, code = product
        self.total = round(price * quantity, 2)

    @discord.ui.button(label="Payer via PayPal", style=discord.ButtonStyle.primary, emoji="💳")
    async def paypal(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        pid, name, desc, price, stock, cat, emoji, active, code = self.product
        oid  = save_order(pid, str(self.buyer.id), str(self.buyer), self.quantity, self.total, "PayPal")
        link = make_paypal_link(self.total, name, oid)
        embed = discord.Embed(
            title="💳 Paiement PayPal",
            description=(
                f"**1.** Cliquez sur **Payer sur PayPal** et effectuez le paiement.\n"
                f"**2.** Revenez ici et cliquez sur **✅ J'ai payé** pour recevoir votre code en DM !\n\n"
                f"⚠️ *Assurez-vous que vos DMs sont activés.*"
            ),
            color=0x003087
        )
        embed.add_field(name="🛒 Article",  value=f"{emoji} {name}",       inline=True)
        embed.add_field(name="💰 Montant",  value=f"**{self.total:.2f}€**", inline=True)
        embed.add_field(name="🆔 Commande", value=f"`#CMD-{oid}`",          inline=True)
        self._disable()
        await interaction.response.edit_message(
            embed=embed,
            view=ConfirmPaymentView(oid, self.buyer, link, self.total, name, emoji)
        )

    @discord.ui.button(label="Payer via Bancontact", style=discord.ButtonStyle.secondary, emoji="🏦")
    async def bancontact(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        pid, name, desc, price, stock, cat, emoji, active, code = self.product
        oid  = save_order(pid, str(self.buyer.id), str(self.buyer), self.quantity, self.total, "Bancontact")
        link = make_bancontact_link(self.total, oid)
        embed = discord.Embed(title="🏦 Paiement Bancontact / Payconiq", color=0x005499)
        embed.add_field(name="🛒 Article",  value=f"{emoji} {name}",       inline=True)
        embed.add_field(name="💰 Montant",  value=f"**{self.total:.2f}€**", inline=True)
        embed.add_field(name="🆔 Commande", value=f"`#CMD-{oid}`",          inline=True)
        link_view = discord.ui.View()
        if link:
            embed.description = (
                f"Cliquez sur **Payer via Bancontact** ci-dessous.\n\n"
                f"✨ **Votre code sera envoyé automatiquement en DM dès confirmation !**"
            )
            link_view.add_item(discord.ui.Button(
                label=f"Payer {self.total:.2f}€ via Bancontact",
                url=link, style=discord.ButtonStyle.link, emoji="🏦"
            ))
        else:
            embed.description = (
                f"**Référence :** `CMD-{oid}`\n"
                f"**Montant :** `{self.total:.2f}€`\n\n"
                f"Effectuez le virement et contactez un admin pour recevoir votre code.\n"
                f"*Configurez `PAYCONIQ_ID` pour les liens automatiques.*"
            )
        embed.set_footer(text="🔒 Assurez-vous que vos DMs sont activés.")
        self._disable()
        await interaction.response.edit_message(embed=embed, view=link_view)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.danger, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        self._disable()
        await interaction.response.edit_message(embed=discord.Embed(description="❌ Commande annulée.", color=0x555555), view=self)

    def _disable(self):
        for item in self.children:
            item.disabled = True


class ConfirmView(discord.ui.View):
    def __init__(self, product, quantity: int, buyer: discord.User):
        super().__init__(timeout=60)
        self.product  = product
        self.quantity = quantity
        self.buyer    = buyer

    @discord.ui.button(label="Oui, je confirme !", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        pid, name, desc, price, stock, cat, emoji, active, code = self.product
        total = round(price * self.quantity, 2)
        embed = discord.Embed(
            title="💰 Mode de paiement",
            description=f"**{emoji} {name}** × {self.quantity} = **{total:.2f}€**\n\nComment souhaitez-vous payer ?",
            color=0x5865F2
        )
        self._disable()
        await interaction.response.edit_message(embed=embed, view=PaymentView(self.product, self.quantity, self.buyer))

    @discord.ui.button(label="Non, annuler", style=discord.ButtonStyle.danger, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, btn: discord.ui.Button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("❌ Ce n'est pas votre commande.", ephemeral=True)
            return
        self._disable()
        await interaction.response.edit_message(embed=discord.Embed(description="❌ Commande annulée.", color=0x555555), view=self)

    def _disable(self):
        for item in self.children:
            item.disabled = True


class ProductSelect(discord.ui.Select):
    def __init__(self, products):
        options = []
        for p in products[:25]:
            pid, name, desc, price, stock, cat, emoji, active, code = p
            stock_label = "∞ en stock" if stock == -1 else f"{stock} restant(s)"
            options.append(discord.SelectOption(
                label=f"{name}  —  {price:.2f}€",
                description=f"{(desc or 'Pas de description')[:80]}  |  {stock_label}",
                value=str(pid),
                emoji=emoji or "📦"
            ))
        super().__init__(placeholder="🛒  Sélectionnez un article…", options=options, min_values=1, max_values=1)
        self._products = {str(p[0]): p for p in products}

    async def callback(self, interaction: discord.Interaction):
        product = self._products[self.values[0]]
        pid, name, desc, price, stock, cat, emoji, active, code = product
        if stock == 0:
            await interaction.response.send_message("❌ Rupture de stock !", ephemeral=True)
            return
        stock_text = "Illimité ♾️" if stock == -1 else f"{stock} disponible(s)"
        embed = discord.Embed(title=f"{emoji}  {name}", description=desc or "Aucune description.", color=0x5865F2)
        embed.add_field(name="💰 Prix",      value=f"**{price:.2f}€**", inline=True)
        embed.add_field(name="📦 Stock",     value=stock_text,          inline=True)
        embed.add_field(name="🏷️ Catégorie", value=cat,                 inline=True)
        embed.add_field(name="\u200b", value="**Êtes-vous sûr(e) de vouloir acheter ?**", inline=False)
        await interaction.response.send_message(embed=embed, view=ConfirmView(product, 1, interaction.user), ephemeral=True)


class ShopView(discord.ui.View):
    def __init__(self, products):
        super().__init__(timeout=300)
        self.add_item(ProductSelect(products))


# ─────────────────────────────────────────────
#  EVENTS
# ─────────────────────────────────────────────
@bot.event
async def on_ready():
    print(f"✅  Bot en ligne : {bot.user}")
    try:
        for guild in bot.guilds:
            bot.tree.copy_global_to(guild=guild)
            synced = await bot.tree.sync(guild=guild)
            print(f"✅  {len(synced)} commande(s) sync sur : {guild.name} ({guild.id})")
    except Exception as e:
        print(f"❌  Erreur sync : {e}")

# ─────────────────────────────────────────────
#  !sync — Force resync manuelle
# ─────────────────────────────────────────────
@bot.command(name="sync")
async def sync_commands(ctx):
    if not ctx.author.guild_permissions.administrator:
        await ctx.send("❌ Réservé aux admins.")
        return
    try:
        bot.tree.copy_global_to(guild=ctx.guild)
        synced = await bot.tree.sync(guild=ctx.guild)
        await ctx.send(f"✅ **{len(synced)} commande(s)** resynchronisées ! Tapez `/` pour les voir.")
    except Exception as e:
        await ctx.send(f"❌ Erreur sync : {e}")

# ─────────────────────────────────────────────
#  COMMANDES SLASH
# ─────────────────────────────────────────────

@bot.tree.command(name="boutique", description="Ouvrir la boutique")
async def boutique(interaction: discord.Interaction):
    products = get_products()
    if not products:
        await interaction.response.send_message("❌ La boutique est vide.", ephemeral=True)
        return
    embed = discord.Embed(
        title="🛍️  Boutique",
        description="Choisissez un article dans le menu ci-dessous.\n🔒 *Paiement via PayPal — code envoyé automatiquement en DM !*",
        color=0x5865F2,
        timestamp=datetime.utcnow()
    )
    for p in products[:9]:
        pid, name, desc, price, stock, cat, emoji, active, code = p
        stock_text = "♾️" if stock == -1 else str(stock)
        embed.add_field(name=f"{emoji}  {name}", value=f"💰 **{price:.2f}€**  |  📦 {stock_text}", inline=True)
    embed.set_footer(text="Code livré automatiquement après paiement ✨")
    await interaction.response.send_message(embed=embed, view=ShopView(products))


@bot.tree.command(name="mescommandes", description="Voir vos commandes")
async def mescommandes(interaction: discord.Interaction):
    conn = sqlite3.connect("shop.db")
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("""
        SELECT o.id, p.name, p.emoji, o.quantity, o.total, o.status, o.payment_method, o.code_sent
        FROM orders o JOIN products p ON o.product_id = p.id
        WHERE o.buyer_id = ? ORDER BY o.created_at DESC LIMIT 10
    """, (str(interaction.user.id),))
    rows = c.fetchall()
    conn.close()
    if not rows:
        await interaction.response.send_message("📭 Aucune commande.", ephemeral=True)
        return
    embed = discord.Embed(title="📋  Mes commandes", color=0xFEE75C)
    icons = {"pending": "🟡", "completed": "✅", "cancelled": "❌"}
    for o in rows:
        code_status = "🔑 Code envoyé" if o["code_sent"] else "⏳ En attente"
        embed.add_field(
            name=f"{o['emoji']}  {o['name']}  —  #CMD-{o['id']}",
            value=f"💰 {o['total']:.2f}€  |  {icons.get(o['status'],'❓')} {o['status']}  |  {code_status}",
            inline=False
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="envoyer_code", description="[ADMIN] Valider une commande et envoyer le code manuellement")
@app_commands.describe(order_id="Numéro de commande (#CMD-X)")
async def envoyer_code(interaction: discord.Interaction, order_id: int):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Réservé aux admins.", ephemeral=True)
        return
    order_info = mark_paid_and_get_info(order_id)
    if not order_info:
        await interaction.response.send_message(f"❌ Commande #CMD-{order_id} introuvable ou déjà traitée.", ephemeral=True)
        return
    success = await send_product_code(order_info)
    if success:
        await interaction.response.send_message(f"✅ Code envoyé à **{order_info['buyer_name']}** pour #CMD-{order_id} !", ephemeral=True)
    else:
        await interaction.response.send_message(f"❌ Impossible d'envoyer le DM à {order_info['buyer_name']}. DMs peut-être désactivés.", ephemeral=True)


@bot.tree.command(name="ajouter_produit", description="[ADMIN] Ajouter un nouveau produit à la boutique")
@app_commands.describe(
    nom="Nom du produit",
    description="Description du produit",
    prix="Prix en euros (ex: 9.99)",
    stock="Stock disponible (-1 = illimité)",
    categorie="Catégorie du produit (ex: Logiciels)",
    emoji="Emoji du produit (ex: 🎮)",
    code_produit="Code d'activation envoyé automatiquement après paiement"
)
async def ajouter_produit(
    interaction: discord.Interaction,
    nom: str,
    prix: float,
    description: str = "",
    stock: int = -1,
    categorie: str = "Général",
    emoji: str = "📦",
    code_produit: str = ""
):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Réservé aux admins.", ephemeral=True)
        return
    if prix <= 0:
        await interaction.response.send_message("❌ Le prix doit être supérieur à 0.", ephemeral=True)
        return

    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute(
        "INSERT INTO products (name, description, price, stock, category, emoji, product_code) VALUES (?,?,?,?,?,?,?)",
        (nom, description, round(prix, 2), stock, categorie, emoji, code_produit)
    )
    pid = c.lastrowid
    conn.commit()
    conn.close()

    paypal_preview = make_paypal_link(round(prix, 2), nom, pid)
    stock_text = "Illimité ♾️" if stock == -1 else str(stock)

    embed = discord.Embed(
        title="✅ Produit ajouté avec succès !",
        color=0x57F287,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🆔 ID",          value=f"`#{pid}`",                                        inline=True)
    embed.add_field(name="🏷️ Nom",         value=f"{emoji} {nom}",                                   inline=True)
    embed.add_field(name="💰 Prix",         value=f"{prix:.2f}€",                                     inline=True)
    embed.add_field(name="📦 Stock",        value=stock_text,                                          inline=True)
    embed.add_field(name="📂 Catégorie",    value=categorie,                                           inline=True)
    embed.add_field(name="🔑 Code produit", value=f"`{code_produit}`" if code_produit else "*Aucun*", inline=True)
    if description:
        embed.add_field(name="📝 Description", value=description, inline=False)
    embed.set_footer(text=f"Ajouté par {interaction.user}")

    link_view = discord.ui.View()
    link_view.add_item(discord.ui.Button(
        label=f"Aperçu lien PayPal — {prix:.2f}€",
        url=paypal_preview,
        style=discord.ButtonStyle.link,
        emoji="💳"
    ))
    await interaction.response.send_message(embed=embed, view=link_view, ephemeral=True)


@bot.tree.command(name="supprimer_produit", description="[ADMIN] Supprimer un produit de la boutique")
@app_commands.describe(produit_id="L'ID du produit à supprimer (visible avec /liste_produits)")
async def supprimer_produit(interaction: discord.Interaction, produit_id: int):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Réservé aux admins.", ephemeral=True)
        return

    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute("SELECT name, emoji, price FROM products WHERE id = ? AND active = 1", (produit_id,))
    row = c.fetchone()

    if not row:
        conn.close()
        await interaction.response.send_message(f"❌ Produit `#{produit_id}` introuvable.", ephemeral=True)
        return

    name, emoji, price = row
    c.execute("UPDATE products SET active = 0 WHERE id = ?", (produit_id,))
    conn.commit()
    conn.close()

    embed = discord.Embed(
        title="🗑️ Produit supprimé",
        description=f"**{emoji} {name}** (`#{produit_id}`) a été retiré de la boutique.",
        color=0xED4245
    )
    embed.add_field(name="💰 Prix", value=f"{price:.2f}€", inline=True)
    embed.set_footer(text=f"Supprimé par {interaction.user}")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="liste_produits", description="[ADMIN] Voir tous les produits avec leurs IDs")
async def liste_produits(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Réservé aux admins.", ephemeral=True)
        return

    conn = sqlite3.connect("shop.db")
    c = conn.cursor()
    c.execute("SELECT id, name, emoji, price, stock, active FROM products ORDER BY id")
    rows = c.fetchall()
    conn.close()

    if not rows:
        await interaction.response.send_message("📭 Aucun produit.", ephemeral=True)
        return

    embed = discord.Embed(title="📦 Liste de tous les produits", color=0x5865F2)
    for pid, name, emoji, price, stock, active in rows:
        stock_text = "♾️" if stock == -1 else str(stock)
        statut = "✅ Actif" if active else "❌ Retiré"
        embed.add_field(
            name=f"{emoji} {name}  —  ID: `#{pid}`",
            value=f"💰 {price:.2f}€  |  📦 {stock_text}  |  {statut}",
            inline=False
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ─────────────────────────────────────────────
#  LANCEMENT
# ─────────────────────────────────────────────
init_db()

if __name__ == "__main__":
    bot.run(TOKEN)
