(()=>{
 const form=document.getElementById('supplier-pricing');if(!form)return;
 const number=s=>{s=s.trim().replace(/R\$| /g,'');if(!s)return NaN;if(s.includes(',')&&s.includes('.'))s=s.replace(/\./g,'');return Number(s.replace(',','.'));};
 const money=n=>n.toLocaleString('pt-BR',{style:'currency',currency:'BRL',minimumFractionDigits:2,maximumFractionDigits:6});
 for(const row of form.querySelectorAll('.pricing-row')){
  const $=s=>row.querySelector(s), sale=$('.sale'), unit=$('.pack-unit'), factor=$('.factor'), basis=$('.basis'), price=$('.price'), preview=$('.price-preview'), base=row.dataset.base;
  function update(){const active=price.value.trim()!=='';const pkg=sale.value==='package';unit.disabled=factor.disabled=!pkg;basis.options[2].disabled=!pkg;if(sale.value==='base')basis.value='base';sale.required=active;basis.required=active;unit.required=factor.required=active&&pkg;const f=pkg?number(factor.value):1,p=number(price.value);const valid=active&&!!sale.value&&!!basis.value&&(!pkg||!!unit.value.trim()&&unit.value.trim().toUpperCase()!==base.toUpperCase())&&Number.isFinite(f)&&f>0&&Number.isFinite(p)&&p>=0;preview.textContent=!active?'Sem preço informado':!valid?'Confira a forma de venda, quantidade e preço.':`${money(basis.value==='base'?p:p/f)} / ${base}${pkg?' • '+money(basis.value==='base'?p*f:p)+' / '+unit.value.toUpperCase()+' ('+f+' '+base+')':''}`;price.setCustomValidity(active&&!valid?'Preencha os dados do preço corretamente.':'');}
  for(const el of [sale,unit,factor,basis,price])el.addEventListener('input',()=>{if(el===sale&&sale.value==='package')basis.value='';update();});update();
 }
})();
