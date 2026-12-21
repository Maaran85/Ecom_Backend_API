from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func, or_
from datetime import datetime
from models import TaxCategory, TaxRule, Product, Category, Dealer, Order, OrderItem

class TaxService:
    @staticmethod
    async def get_applicable_tax_rule(db: AsyncSession, product_id: int, product: Optional[Product] = None):
        """
        Finds the applicable tax rule for a product.
        Priority:
        1. Product-specific rule
        2. Category-level rule
        3. Fallback (e.g., Default 18% or configured default)
        """
        if product is None and product_id:
            product = await db.get(Product, product_id)
        if not product:
            return None

        # 1. Product-specific rule
        if product.tax_rule_id:
            rule = await db.get(TaxRule, product.tax_rule_id)
            if rule and rule.is_active:
                return rule
                
        # 2. Category-level rule
        # Search for rules matching the category
        result = await db.execute(
            select(TaxRule)
            .where(and_(TaxRule.category_id == product.category_id, TaxRule.is_active == True))
            .order_by(TaxRule.priority.desc())
            .limit(1)
        )
        rule = result.scalar_one_or_none()
        if rule:
            return rule
            
        # Optional: check parent category if no rule on direct category
        if product.category_id:
             category = await db.get(Category, product.category_id)
             if category and category.parent_id:
                 result = await db.execute(
                     select(TaxRule)
                     .where(and_(TaxRule.category_id == category.parent_id, TaxRule.is_active == True))
                     .order_by(TaxRule.priority.desc())
                     .limit(1)
                 )
                 rule = result.scalar_one_or_none()
                 if rule:
                     return rule

        # 3. Global fallback rule
        result = await db.execute(
            select(TaxRule)
            .where(and_(TaxRule.category_id.is_(None), TaxRule.product_id.is_(None), TaxRule.is_active == True))
            .order_by(TaxRule.priority.desc())
            .limit(1)
        )
        rule = result.scalar_one_or_none()
        if rule:
            return rule

        return None

    @staticmethod
    async def calculate_item_tax(
        db: AsyncSession,
        base_price: float,
        qty: int,
        product_id: int,
        buyer_state: Optional[str] = None,
        seller_state: Optional[str] = None,
        is_inclusive: bool = True,
        product: Optional[Product] = None,
        tax_category: Optional[TaxCategory] = None,
        strict_state_validation: bool = False,
    ):
        """
        Parses pricing into Net Taxable Value and Tax Amounts.
        Supports Inter-state (IGST) vs Intra-state (CGST+SGST).
        If is_inclusive is True, base_price includes tax. If False, base_price excludes tax.
        Accepts pre-loaded product and tax_category to avoid redundant queries during checkout.
        When strict_state_validation is True, both buyer_state and seller_state are strictly required.
        """
        if strict_state_validation:
            if not buyer_state or not str(buyer_state).strip():
                raise ValueError("Buyer state is required for strict tax calculation")
            if not seller_state or not str(seller_state).strip():
                raise ValueError("Seller state is required for strict tax calculation")
        if product is None and product_id:
            product = await db.get(Product, product_id)

        rule = await TaxService.get_applicable_tax_rule(db, product_id, product=product)
        
        # Default if no rule found
        cgst_rate = 0.0
        sgst_rate = 0.0
        igst_rate = 0.0
        tax_category_id = None
        
        if tax_category:
            tax_category_id = tax_category.id
            cgst_rate = tax_category.cgst_rate
            sgst_rate = tax_category.sgst_rate
            igst_rate = tax_category.igst_rate
        elif product and product.tax_category_id:
            tax_category = await db.get(TaxCategory, product.tax_category_id)
            if tax_category:
                tax_category_id = tax_category.id
                cgst_rate = tax_category.cgst_rate
                sgst_rate = tax_category.sgst_rate
                igst_rate = tax_category.igst_rate
        elif rule and rule.tax_category_id:
            tax_category = await db.get(TaxCategory, rule.tax_category_id)
            if tax_category:
                tax_category_id = tax_category.id
                cgst_rate = tax_category.cgst_rate
                sgst_rate = tax_category.sgst_rate
                igst_rate = tax_category.igst_rate
                
        is_inter_state = buyer_state != seller_state if (buyer_state and seller_state) else False
        
        # Determine total applicable rate
        total_rate = igst_rate if is_inter_state else (cgst_rate + sgst_rate)
        
        if is_inclusive:
            # The price passed in is INCLUSIVE of this rate.
            # Math: Net Taxable Value = Inclusive Price / (1 + Rate%)
            gross_value = base_price * qty
            taxable_amount = gross_value / (1 + (total_rate / 100))
            total_tax = gross_value - taxable_amount
        else:
            # The price passed in is EXCLUSIVE of this rate.
            taxable_amount = base_price * qty
            total_tax = taxable_amount * (total_rate / 100)
            gross_value = taxable_amount + total_tax
        
        # Split GST components
        cgst_amount = 0.0
        sgst_amount = 0.0
        igst_amount = 0.0
        
        if is_inter_state:
            igst_amount = total_tax
        else:
            # Assuming CGST and SGST are equal splits of the total, which they usually are in India
            cgst_amount = total_tax / 2
            sgst_amount = total_tax / 2
            
        return {
            "tax_category_id": tax_category_id,
            "taxable_amount": round(taxable_amount, 2),
            "cgst_rate": cgst_rate,
            "sgst_rate": sgst_rate,
            "igst_rate": igst_rate,
            "cgst_amount": round(cgst_amount, 2),
            "sgst_amount": round(sgst_amount, 2),
            "igst_amount": round(igst_amount, 2),
            "total_tax": round(total_tax, 2),
            "is_inter_state": is_inter_state
        }
    
    @staticmethod
    async def generate_tax_invoice_number(db: AsyncSession) -> str:
        """Generates a strictly sequential unique tax invoice number like TAX-2026-000042"""
        from models.invoice import OrderInvoice
        year = datetime.now().year
        prefix = f"TAX-{year}-"
        
        # Efficiently fetch the maximum existing invoice number using index
        result = await db.execute(
            select(func.max(OrderInvoice.invoice_number))
            .where(OrderInvoice.invoice_number.like(f"{prefix}%"))
        )
        max_inv = result.scalar_one_or_none()
        
        max_seq = 0
        if max_inv:
            try:
                seq_part = str(max_inv).replace(prefix, "").strip()
                max_seq = int(seq_part)
            except (ValueError, TypeError):
                max_seq = 0
                
        next_seq = max_seq + 1
        generated_number = f"{prefix}{str(next_seq).zfill(6)}"
        return generated_number

    @staticmethod
    async def create_order_invoice_with_retry(
        db: AsyncSession,
        order_id: int,
        dealer_id,
        total_amount: float,
        tax_amount: float,
        max_retries: int = 5
    ):
        """
        Inserts an OrderInvoice with resilience against concurrent invoice-number uniqueness collisions.
        Uses a transaction savepoint (begin_nested) so that collisions roll back only the savepoint,
        allowing invoice number recalculation without invalidating the parent transaction.
        Only retries when the error is confirmed to be an invoice_number unique constraint violation.
        """
        from models.invoice import OrderInvoice
        from sqlalchemy import insert as sql_insert
        from sqlalchemy.exc import IntegrityError
        
        last_error = None
        for attempt in range(max_retries):
            invoice_num = await TaxService.generate_tax_invoice_number(db)
            try:
                async with db.begin_nested():
                    res = await db.execute(
                        sql_insert(OrderInvoice).values(
                            order_id=order_id,
                            dealer_id=dealer_id,
                            invoice_number=invoice_num,
                            total_amount=total_amount,
                            tax_amount=tax_amount,
                            is_reverse_charge=False
                        ).returning(OrderInvoice.id)
                    )
                    return invoice_num
            except IntegrityError as exc:
                last_error = exc
                # Confirm the failure is specifically an invoice_number uniqueness collision
                err_str = str(exc).lower()
                is_invoice_collision = (
                    "invoice_number" in err_str or
                    "order_invoices_invoice_number_key" in err_str or
                    "unique constraint" in err_str and "invoice" in err_str
                )
                if not is_invoice_collision:
                    raise exc
                # If collision and attempts remain, loop recalculates func.max on the next attempt
                continue

        if last_error:
            raise last_error

    @staticmethod
    async def apply_dynamic_product_pricing(
        db: AsyncSession,
        products,
        tax_categories_cache: Optional[dict] = None
    ):
        """
        Dynamically calculates product GST, MRP (inclusive), selling price, and discount amount
        from the current applicable TaxCategory/TaxRule configuration at view/preview time.
        Does NOT persist calculated values to database rows, ensuring historical immutability
        and allowing subsequent configuration changes to reflect immediately.
        Uses set_committed_value so SQLAlchemy Unit-of-Work does NOT mark records as dirty.
        """
        from sqlalchemy.orm.attributes import set_committed_value

        if products is None:
            return None

        is_single = not isinstance(products, (list, tuple, set))
        prod_list = [products] if is_single else list(products)
        if not prod_list:
            return products

        tax_map = tax_categories_cache
        if tax_map is None:
            tc_res = await db.execute(select(TaxCategory).where(TaxCategory.is_active == True))
            tax_map = {}
            for tc in tc_res.scalars().all():
                rate = tc.igst_rate if (tc.igst_rate is not None and tc.igst_rate > 0) else ((tc.cgst_rate or 0.0) + (tc.sgst_rate or 0.0))
                tax_map[tc.id] = float(rate)

        # Fetch active campaign participations for all dealers in this product batch
        dealer_ids = set()
        for p in prod_list:
            if not p:
                continue
            if getattr(p, "dealer_id", None):
                dealer_ids.add(p.dealer_id)
            children = p.__dict__.get("children")
            if children and isinstance(children, list):
                for c in children:
                    if getattr(c, "dealer_id", None):
                        dealer_ids.add(c.dealer_id)

        dealer_campaigns_map: dict = {}
        if dealer_ids:
            from datetime import datetime, timezone
            from models.flash_sale import FlashSale, CampaignParticipation
            now_utc = datetime.now(timezone.utc)
            camp_res = await db.execute(
                select(
                    CampaignParticipation.dealer_id,
                    CampaignParticipation.discount_percentage,
                    CampaignParticipation.product_ids,
                    FlashSale.name,
                )
                .join(FlashSale, CampaignParticipation.campaign_id == FlashSale.id)
                .where(
                    CampaignParticipation.dealer_id.in_(list(dealer_ids)),
                    CampaignParticipation.status == "ACTIVE",
                    FlashSale.is_active == True,
                    FlashSale.status.notin_(["DRAFT", "CANCELLED"]),
                    FlashSale.start_time <= now_utc,
                    FlashSale.end_time >= now_utc,
                )
            )
            for d_id, d_pct, d_pids, camp_name in camp_res.all():
                if d_pct and float(d_pct) > 0 and d_pids:
                    pid_set = {str(pid) for pid in d_pids}
                    dealer_campaigns_map.setdefault(d_id, []).append((float(d_pct), pid_set, camp_name))

        def _best_discount_info(base_pct: float, d_id, prod_id, parent_id=None) -> tuple[float, Optional[str]]:
            best_camp = 0.0
            winning_camp: Optional[str] = None
            if not d_id or d_id not in dealer_campaigns_map:
                return min(100.0, base_pct), winning_camp
            p_str = str(prod_id) if prod_id is not None else None
            par_str = str(parent_id) if parent_id is not None else None
            for camp_pct, pid_set, camp_name in dealer_campaigns_map[d_id]:
                if (p_str and p_str in pid_set) or (par_str and par_str in pid_set):
                    if camp_pct > best_camp:
                        best_camp = camp_pct
                        winning_camp = camp_name
            total_disc = min(100.0, base_pct + best_camp)
            return total_disc, winning_camp

        for p in prod_list:
            if not p:
                continue
            base = float(p.dealer_price) if getattr(p, "dealer_price", None) is not None else 0.0

            # Resolve dynamic tax rate from current configuration
            t_rate = 0.0
            if getattr(p, "tax_category_id", None) in tax_map:
                t_rate = tax_map[p.tax_category_id]
            elif getattr(p, "tax_rule_id", None):
                rule = await TaxService.get_applicable_tax_rule(db, p.id, product=p)
                if rule and rule.tax_category_id in tax_map:
                    t_rate = tax_map[rule.tax_category_id]
            elif getattr(p, "tax_perc", None) is not None:
                t_rate = float(p.tax_perc)

            t_price = round(base * (t_rate / 100.0), 2)
            mrp_val = round(base + t_price, 2)
            if not hasattr(p, "_base_discount_percentage"):
                base_disc_pct = float(p.discount_percentage) if getattr(p, "discount_percentage", None) is not None else 0.0
                setattr(p, "_base_discount_percentage", base_disc_pct)
            else:
                base_disc_pct = float(getattr(p, "_base_discount_percentage"))
            disc_pct, winning_camp = _best_discount_info(
                base_disc_pct,
                getattr(p, "dealer_id", None),
                getattr(p, "id", None),
                getattr(p, "parent_product_id", None),
            )
            if disc_pct > 0:
                sp_val = round(mrp_val * (1.0 - (disc_pct / 100.0)), 2)
                disc_amt = round(mrp_val - sp_val, 2)
            else:
                sp_val = mrp_val
                disc_amt = 0.0

            set_committed_value(p, "tax_perc", t_rate)
            set_committed_value(p, "tax_price", t_price)
            set_committed_value(p, "mrp", mrp_val)
            set_committed_value(p, "selling_price", sp_val)
            set_committed_value(p, "discount_price", disc_amt)
            if disc_pct > base_disc_pct:
                set_committed_value(p, "discount_percentage", int(round(disc_pct)))
            setattr(p, "campaign_name", winning_camp)

            # Apply recursively to child variants only if already loaded in instance dict (avoids async MissingGreenlet)
            children = p.__dict__.get("children")
            if children and isinstance(children, list):
                for c in children:
                    c_base = float(c.dealer_price) if getattr(c, "dealer_price", None) is not None else base
                    c_tax_cat = c.tax_category_id if getattr(c, "tax_category_id", None) is not None else getattr(p, "tax_category_id", None)
                    c_tax_rate = tax_map.get(c_tax_cat, t_rate)
                    c_tax_amt = round(c_base * (c_tax_rate / 100.0), 2)
                    c_mrp = round(c_base + c_tax_amt, 2)
                    if not hasattr(c, "_base_discount_percentage"):
                        c_base_disc = float(c.discount_percentage) if getattr(c, "discount_percentage", None) is not None else base_disc_pct
                        setattr(c, "_base_discount_percentage", c_base_disc)
                    else:
                        c_base_disc = float(getattr(c, "_base_discount_percentage"))
                    c_disc, c_winning_camp = _best_discount_info(
                        c_base_disc,
                        getattr(c, "dealer_id", None) or getattr(p, "dealer_id", None),
                        getattr(c, "id", None),
                        getattr(c, "parent_product_id", None) or getattr(p, "id", None),
                    )
                    if c_disc > 0:
                        c_sp = round(c_mrp * (1.0 - (c_disc / 100.0)), 2)
                        c_disc_amt = round(c_mrp - c_sp, 2)
                    else:
                        c_sp = c_mrp
                        c_disc_amt = 0.0

                    set_committed_value(c, "tax_perc", c_tax_rate)
                    set_committed_value(c, "tax_price", c_tax_amt)
                    set_committed_value(c, "mrp", c_mrp)
                    set_committed_value(c, "selling_price", c_sp)
                    set_committed_value(c, "discount_price", c_disc_amt)
                    if c_disc > c_base_disc:
                        set_committed_value(c, "discount_percentage", int(round(c_disc)))
                    setattr(c, "campaign_name", c_winning_camp)

        return products


