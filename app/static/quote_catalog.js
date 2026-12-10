(()=>{
 const $=id=>document.getElementById(id), input=$('product-search'), results=$('quote-results'), status=$('lookup-status'), selected=$('quote-selected'), hidden=$('catalog-items');
 if(!input||!selected)return;
 let items=[], epoch=0;
 const sync=()=>{hidden.value=JSON.stringify(items.map(p=>(p.manual?{key:p.catalog_barcode,qty:p.qty,manual:true,code:p.code,description:p.description,unit:p.unit,remember:p.remember,cost:p.cost}:{key:p.catalog_barcode,qty:p.qty,code:p.code,description:p.description,unit:p.unit,barcode:p.barcode})));saveDraft();};
 const form=$('quote-form'), draftStatus=$('draft-status'), tokenInput=$('draft-token'), fileInput=form.elements.product_file;
 const editing=!!form.dataset.edit;
 const storageKey='cotacao-rascunho-v1:'+form.dataset.user+(editing?':edit:'+form.dataset.edit:'');
 const fields=()=>Array.from(form.querySelectorAll('[name^=keep_],[name^=qty_]'));
 const norm=v=>String(v||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').trim().toLowerCase().replace(/\s+/g,' ');
 const sameProduct=(a,b)=>norm(a.description)===norm(b.description)&&norm(a.unit)===norm(b.unit);
 const goodQty=v=>/^\d+(?:[,.]\d{1,4})?$/.test(String(v).trim())&&Number(String(v).replace(',','.'))>0&&Number(String(v).replace(',','.'))<1e10;
 let savedFile=null, filePending=false, fileIssue='', fileGeneration=0, restoring=true;
 const token=()=>globalThis.crypto?.randomUUID?.()||Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
 function saveDraft(){
   if(restoring)return;
   const data={token:token(),title:form.elements.title.value,deadline:form.elements.deadline.value,suppliers:Array.from(form.querySelectorAll('[name=suppliers]:checked'),e=>e.value),items, existing:fields().map(e=>({name:e.name,value:e.value,checked:e.checked})), file:savedFile,fileIssue,updated:new Date().toISOString()};
   tokenInput.value=data.token;
   try{localStorage.setItem(storageKey,JSON.stringify(data));draftStatus.textContent='Rascunho salvo neste navegador às '+new Date().toLocaleTimeString('pt-BR')+(filePending?' — salvando planilha...':fileIssue?' — '+fileIssue:'')+'.';}
   catch(e){
     if(data.file){try{localStorage.setItem(storageKey,JSON.stringify({...data,file:null,fileIssue:'Planilha não coube no armazenamento; selecione-a novamente ao retornar'}));draftStatus.textContent='Dados da cotação salvos, mas a planilha não coube no armazenamento. Se sair, selecione-a novamente.';return;}catch(_){} }
     draftStatus.textContent='Não foi possível salvar o rascunho (armazenamento indisponível ou cheio). Não feche a tela antes de concluir.';
   }
 }
 function restoreDraft(){
   try{
     const d=JSON.parse(localStorage.getItem(storageKey)||'null');if(!d)return;
     form.elements.title.value=d.title||'';form.elements.deadline.value=d.deadline||'';
     for(const cb of form.querySelectorAll('[name=suppliers]'))if(!cb.disabled)cb.checked=(d.suppliers||[]).includes(cb.value);
     if(Array.isArray(d.items))items=d.items.filter(p=>p&&typeof p.catalog_barcode==='string').map(p=>({...p,qty:String(p.qty??'1')}));
     for(const x of d.existing||[]){const el=fields().find(e=>e.name===x.name);if(el&&!el.disabled&&!el.readOnly){if(el.type==='checkbox')el.checked=x.checked;else el.value=x.value;}}
     tokenInput.value=d.token||'';savedFile=d.file||null;fileIssue=d.fileIssue||'';
     if(savedFile){try{const bytes=Uint8Array.from(atob(savedFile.data),c=>c.charCodeAt(0));const dt=new DataTransfer();dt.items.add(new File([bytes],savedFile.name,{type:savedFile.type}));fileInput.files=dt.files;}catch(e){savedFile=null;fileIssue='Selecione a planilha novamente.';}}
     draftStatus.textContent='Rascunho recuperado. Você pode continuar editando.'+(fileIssue?' '+fileIssue:'');
   }catch(e){draftStatus.textContent='Não foi possível recuperar o rascunho neste navegador.';}
 }
 {
 fileInput.addEventListener('change',()=>{
   const generation=++fileGeneration, file=fileInput.files[0];savedFile=null;fileIssue='';filePending=false;
   if(!file){saveDraft();return;}
   if(file.size>2*1024*1024){fileIssue='Planilha maior que 2 MB: selecione-a novamente se sair da tela';saveDraft();return;}
   filePending=true;fileIssue='Selecione a planilha novamente se sair antes de terminar o salvamento';saveDraft();
   const reader=new FileReader();reader.onload=()=>{if(generation!==fileGeneration)return;filePending=false;fileIssue='';savedFile={name:file.name,type:file.type,data:String(reader.result).split(',')[1]};saveDraft();};reader.onerror=()=>{if(generation!==fileGeneration)return;filePending=false;fileIssue='Não foi possível salvar a planilha; selecione-a novamente ao retornar';saveDraft();};reader.readAsDataURL(file);
 });
 form.addEventListener('input',e=>{if(e.target!==fileInput&&e.target!==input)saveDraft();});
 form.addEventListener('change',e=>{if(e.target!==fileInput)saveDraft();});
 form.addEventListener('submit',e=>{const bad=items.findIndex(p=>!goodQty(p.qty));if(bad>=0){e.preventDefault();focusQuantity(selected.rows[bad].querySelector('input'),'Quantidade inválida. Use um valor positivo com até quatro casas decimais.');return;}if(filePending){e.preventDefault();draftStatus.textContent='Aguarde o salvamento da planilha e tente criar novamente.';return;}if(fileIssue&&!fileInput.files.length){e.preventDefault();draftStatus.textContent='Selecione novamente a planilha ou clique em Remover planilha antes de criar.';return;}saveDraft();});
 $('draft-remove-file').onclick=()=>{++fileGeneration;filePending=false;savedFile=null;fileIssue='';fileInput.value='';saveDraft();};
 $('draft-save').onclick=()=>saveDraft();
 $('draft-discard').onclick=()=>{if(!confirm('Descartar todos os dados deste rascunho?'))return;restoring=true;try{localStorage.removeItem(storageKey);}catch(e){draftStatus.textContent='Não foi possível excluir o rascunho.';restoring=false;return;}++fileGeneration;filePending=false;savedFile=null;fileIssue='';items=[];form.reset();if(!editing){form.elements.title.value='';form.elements.deadline.value='';for(const cb of form.querySelectorAll('[name=suppliers]'))cb.checked=false;}fileInput.value='';tokenInput.value='';draw();restoring=false;draftStatus.textContent='Rascunho descartado.';};
 }
 function draw(){selected.replaceChildren();for(const p of items){const tr=document.createElement('tr'), info=document.createElement('td'), qtyCell=document.createElement('td'), action=document.createElement('td'), qty=document.createElement('input'), remove=document.createElement('button');info.textContent=`${p.code} — ${p.description} (${p.unit})`;qty.type='text';qty.inputMode='decimal';qty.required=true;qty.value=p.qty;qty.setAttribute('aria-label',`Quantidade de ${p.description}`);qty.oninput=()=>{p.qty=qty.value;qty.setCustomValidity(goodQty(qty.value)?'':'Informe quantidade positiva com até quatro casas decimais.');sync();};qty.setCustomValidity(goodQty(qty.value)?'':'Informe quantidade positiva com até quatro casas decimais.');qtyCell.append(qty);remove.type='button';remove.textContent='Remover';remove.onclick=()=>{items=items.filter(x=>x!==p);draw();};action.append(remove);tr.append(info,qtyCell,action);selected.append(tr);}sync();}
 function focusQuantity(field,message){
   results.replaceChildren();input.value='';status.textContent=message;
   field.scrollIntoView({block:'center'});field.focus();field.select();
 }
 function add(p){
   if(editing){
     const codes=[p.code,p.catalog_barcode];
     if(p.barcode&&String(p.barcode).replace(/0/g,''))codes.push(p.barcode);
     const rows=Array.from(form.querySelectorAll('[data-existing-code]')).filter(r=>r.dataset.existingCode&&codes.includes(r.dataset.existingCode));
     if(rows.length>1){status.textContent='Há mais de um item com este código. Ajuste as quantidades na lista de produtos já incluídos.';return;}
     if(rows.length===1){
       if(!sameProduct(p,{description:rows[0].dataset.existingDescription,unit:rows[0].dataset.existingUnit})){status.textContent='Código já utilizado por outro produto nesta cotação. Use Produto manual para incluir um item separado.';return;}
       if(form.elements.append_only){status.textContent='Este produto já está na cotação e será preservado.';return;}
       const row=rows[0], keep=row.querySelector('[name^=keep_]'), qty=row.querySelector('[name^=qty_]');
       keep.checked=true;
       focusQuantity(qty,`Produto já na cotação: ${p.description}. Altere a quantidade total e salve as alterações.`);saveDraft();return;
     }
   }
   const index=items.findIndex(x=>x.catalog_barcode===p.catalog_barcode||(!x.manual&&x.code&&x.code===p.code));
   if(index>=0&&!sameProduct(items[index],p)){status.textContent='Código já utilizado por outro produto. Use Produto manual para incluir um item separado.';return;}
   if(index>=0){focusQuantity(selected.rows[index].querySelector('input'),`Produto já incluído: ${p.description}. Altere a quantidade total na lista.`);return;}
   items.push({...p,qty:'1'});draw();status.textContent=`Adicionado: ${p.description}. Confira a quantidade.`;results.replaceChildren();input.value='';input.focus();
 }
 async function search(mode){const q=input.value.trim();if(!q)return;const token=++epoch;results.replaceChildren();status.textContent='Buscando…';try{const r=await fetch(`/admin/cotacoes/buscar-produtos?${new URLSearchParams({q,modo:mode})}`);if(!r.ok)throw Error();const data=await r.json();if(token!==epoch)return;if(mode==='code'&&data.products.length===1&&!data.more){add(data.products[0]);return;}if(mode==='code'&&!data.products.length&&!data.more){openManual(q);status.textContent='Código não localizado. Inclua o produto manualmente nesta cotação.';return;}status.textContent=data.products.length?'Selecione o produto correto.':'Produto não localizado no cadastro.';if(data.more)status.textContent+=' Refine a busca.';for(const p of data.products){const b=document.createElement('button');b.type='button';b.textContent=`${p.code} — ${p.description} (${p.unit})`;b.onclick=()=>add(p);results.append(b);}}catch(e){if(token===epoch)status.textContent='Não foi possível buscar. Confira a conexão e tente novamente.';}}
 function openManual(code=''){
   $('manual-description').value='';$('manual-unit').value='UN';$('manual-qty').value='1';$('manual-status').textContent=code?'Código lido não localizado: '+code+'. Será usado um código interno automático.':'';$('manual-dialog').showModal();$('manual-description').focus();
 }
 $('manual-open').onclick=()=>openManual();
 $('manual-cancel').onclick=()=>$('manual-dialog').close();
 $('manual-dialog').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('manual-add').click();}});
 $('manual-add').onclick=()=>{
   const description=$('manual-description').value.trim(), unit=$('manual-unit').value, qty=$('manual-qty').value.trim();
   if(!description||description.length>255||!goodQty(qty)){$('manual-status').textContent='Confira a descrição e a quantidade positiva (até quatro casas decimais).';return;}
   const same=items.findIndex(p=>sameProduct(p,{description,unit}));
   if(same>=0){$('manual-dialog').close();focusQuantity(selected.rows[same].querySelector('input'),'Produto já incluído. Ajuste a quantidade total.');return;}
   if(editing){const rows=Array.from(form.querySelectorAll('[data-existing-code]')).filter(r=>sameProduct({description,unit},{description:r.dataset.existingDescription,unit:r.dataset.existingUnit}));if(rows.length){$('manual-dialog').close();if(rows.length===1&&!form.elements.append_only){rows[0].querySelector('[name^=keep_]').checked=true;focusQuantity(rows[0].querySelector('[name^=qty_]'),'Produto já incluído. Ajuste a quantidade total.');saveDraft();}else status.textContent='Produto já existente; confira a lista.';return;}}
   const used=new Set(items.map(p=>p.code));let n=1;while(used.has('MAN-'+String(n).padStart(4,'0')))n++;
   const code='MAN-'+String(n).padStart(4,'0');
   items.push({manual:true,catalog_barcode:'manual:'+token(),code,description,unit,qty});$('manual-dialog').close();draw();status.textContent='Adicionado: '+description+' — código interno automático ao salvar.';input.value='';results.replaceChildren();
 };
 $('search-button').onclick=()=>search(/^\d+$/.test(input.value.trim())?'code':'description');input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('search-button').click();}});input.addEventListener('barcode-read',e=>{input.value=e.detail;search('code');});
 // Restaura seleção após erro de validação sem confiar em descrições vindas do cliente.
 try{const draft=JSON.parse(hidden.value);if(Array.isArray(draft))for(const p of draft){if(typeof p.key==='string')items.push(p.manual?{...p,catalog_barcode:p.key,qty:String(p.qty??'1')}:{catalog_barcode:p.key,code:p.code||p.key,description:p.description||'Produto do cadastro (seleção recuperada)',unit:p.unit||'',barcode:p.barcode||'',qty:String(p.qty??'1')});}}catch(e){}restoreDraft();
 // Rascunhos da V7.38 podem conter códigos digitados; converta-os sem perder itens.
 let manualNumber=0;const keys=new Set();for(const p of items){if(p.manual){p.code='MAN-'+String(++manualNumber).padStart(4,'0');if(keys.has(p.catalog_barcode))p.catalog_barcode='manual:'+token();p.remember=false;delete p.cost;}keys.add(p.catalog_barcode);}
 draw();restoring=false;if(items.length)saveDraft();
})();
